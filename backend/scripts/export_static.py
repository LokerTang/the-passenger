"""导出静态只读数据，供移动端（APK）使用。

移动端没有 Python 后端，也不联网抓取。做法是把「城市 × 1–5 小时」的可达结果
离线预计算好，压成 JSON 打进 APK，前端直读。

用法：
  python backend/scripts/export_static.py                      # 导出到 frontend/public/static-data
  python backend/scripts/export_static.py --out dist-data      # 自定义输出目录
  python backend/scripts/export_static.py --hours 3,5          # 只导部分档位
  python backend/scripts/export_static.py --min-lines 60       # 数据太薄的城市跳过
  python backend/scripts/export_static.py --bundle release/mobile-data.json
                                                               # 额外产出整包，给移动端「数据更新」用

产物：
  静态目录/index.json          —— 城市清单 + 元信息（schema、data_version、生成时间）
  静态目录/<city>.json         —— 单城的 { "3": <结果>, "5": <结果> }
  整包文件（可选）              —— { schema, data_version, index, cities }，一次下载全部城市

离线模式即可运行（只读本地缓存，不碰 12306）。
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

from app.core.script_settings import script_settings  # noqa: E402
from app.repos.cache_repo import CacheRepo  # noqa: E402
from app.repos.station_repo import get_station_repo  # noqa: E402
from app.crawler.client import TwelveClient  # noqa: E402
from app.crawler.parser import DEFAULT_TRAIN_TYPES  # noqa: E402
from app.services.reach_service import ReachService  # noqa: E402
from build_queue import QUEUE  # noqa: E402

# 移动端只需要展示用的字段，砍掉 isochrones / 每趟车明细等体积大头
POINT_KEYS = ("name", "place", "city", "province", "lng", "lat", "minutes", "price", "trains")
STATION_KEYS = ("station", "code", "city", "county", "province", "minutes", "price",
                "discount", "train_count", "first_dep", "last_dep", "precision")
COUNTY_KEYS = ("county", "minutes", "price", "station_count")
TRANSFER_KEYS = ("station", "city", "county", "province", "lng", "lat", "minutes", "wait",
                 "hub", "hub_station", "price", "estimated")
TRANSFER_LEG_KEYS = ("code", "from", "to", "dep", "arr", "minutes")

# 数据结构版本：mobile-data 包与 APK 内置数据共用同一口径。
# 改动 JSON 结构（增删字段、改层级）时必须 +1，客户端的 SUPPORTED_SCHEMA 同步改，
# 否则旧 APK 会拉到解析不了的数据。
#
# v3：城市条目新增 province / pinyin，供移动端做「省→市」分组与拼音搜索。
#     缺这两个字段时旧客户端只是不做分组，但新客户端分组会退化成「其他」，
#     所以升版本、重发数据包，两边口径保持一致。
SCHEMA = 3


def _load_provinces() -> dict[str, str]:
    """city_norm → 省全称。stations.csv 里每个站都带 province，够用了。"""
    path = BACKEND / "data" / "stations.csv"
    out: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                key = row.get("city_norm") or row.get("city")
                prov = row.get("province")
                if key and prov:
                    out.setdefault(key, prov)
    except Exception as exc:  # noqa: BLE001
        print(f"读取省份失败（{exc}），province 将留空")
    return out


def _pinyin(city: str) -> tuple[str, str]:
    """城市全拼与首字母：搜索支持「shenzhen」「sz」两种打法。

    首字母必须在这里算：拼音是连写的（shijiazhuang），前端拿不到音节边界。
    缺库时直接报错（以前静默返回空串，会导出没有拼音的静态包，APK 搜索退化）。
    """
    try:
        from pypinyin import lazy_pinyin
    except ImportError as exc:  # pragma: no cover - 正常装齐依赖不会走到
        raise RuntimeError(
            "导出静态包需要 pypinyin：pip install -r backend/requirements.txt"
        ) from exc
    parts = lazy_pinyin(city)
    return "".join(parts), "".join(p[0] for p in parts if p)


def _slim(res: dict) -> dict:
    points = [{k: p.get(k) for k in POINT_KEYS} for p in res.get("points", [])]
    groups = []
    for g in res.get("groups", []):
        cities = []
        for c in g.get("cities", []):
            counties = []
            for co in c.get("counties", []):
                entry = {k: co.get(k) for k in COUNTY_KEYS}
                entry["stations"] = [
                    {k: s.get(k) for k in STATION_KEYS} for s in co.get("stations", [])
                ]
                # 聚合结果里区县节点没有 station_count（只有 stations 列表），
                # 直接 get 会写出 null，这里补上真实站数
                entry["station_count"] = len(entry["stations"])
                counties.append(entry)
            cities.append(
                {
                    "city": c.get("city"),
                    "minutes": c.get("minutes"),
                    "station_count": c.get("station_count"),
                    "counties": counties,
                }
            )
        groups.append({"province": g.get("province"), "cities": cities})
    stats = res.get("stats", {})
    query = res.get("query", {})
    # 一次中转估算（附加字段）：老客户端不读它也能照常显示直达结果
    transfers = []
    for tr in res.get("transfers") or []:
        item = {k: tr.get(k) for k in TRANSFER_KEYS}
        item["legs"] = [
            {k: leg.get(k) for k in TRANSFER_LEG_KEYS} for leg in (tr.get("legs") or [])
        ]
        transfers.append(item)
    return {
        "points": points,
        "groups": groups,
        "transfers": transfers,
        "reference_date": query.get("reference_date") or stats.get("reference_date"),
        "county_count": stats.get("county_count"),
        "station_count": stats.get("station_count"),
    }


async def run(
    cities: list[str],
    hours: list[int],
    out: Path,
    min_lines: int,
    bundle_path: Path | None = None,
    data_version: str = "",
) -> None:
    settings = script_settings(
        # 导出是离线快照，口径是「库里有的都导出来」，日期由 reference_date 诚实交代；
        # 复用窗口跟着 config 的 7 天收紧会丢数据 —— 实测点数从 7497 掉到 3418、
        # 29 城掉到 21 城，用户能去的地方凭空少一半。刷新新鲜度是 build_snapshot
        # 的事（那边 --reuse-days 3 才会真正重抓），与这里无关。
        cache_reuse_days=30,
        stale_fallback_days=0,  # 导出保持原有 30 天口径，不引入交互查询的 45 天兜底
        offline=True,  # 只读缓存，绝不联网
    )
    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(settings.db_path)
    # 每次导出前例行体检 station_hsr（只读 od_cache 推导，结果会立刻用于本轮选站）
    health = cache.audit_station_hsr()
    if health["flipped"] or health["removed"]:
        print(
            f"站标体检：翻正 {health['flipped']} 条 / 清理无证据负标记 {health['removed']} 条"
        )
    client = TwelveClient(settings)
    svc = ReachService(settings, repo, cache, client)

    async def noop(_evt: dict) -> None:
        return None

    out.mkdir(parents=True, exist_ok=True)
    provinces = _load_provinces()
    index_cities = []
    total_points = 0
    # 打包用的整包缓存：避免为了生成 bundle 再读一遍 29 个文件
    payloads: dict[str, dict] = {}

    for city in cities:
        per_city: dict[str, dict] = {}
        py_full, py_init = _pinyin(city)
        lines = 0
        center = None
        for h in hours:
            try:
                res = await svc.search(city, h * 60, None, list(DEFAULT_TRAIN_TYPES), False, noop)
            except Exception as exc:  # noqa: BLE001
                print(f"  {city} {h}h 失败：{exc}")
                continue
            lines = max(lines, len(res.get("points", [])))
            if center is None:
                center = (res.get("query") or {}).get("origin_center")
            slim = _slim(res)
            if slim["points"]:
                per_city[str(h)] = slim
        if lines < min_lines:
            print(f"跳过 {city}（仅 {lines} 站，低于 {min_lines}）")
            continue
        if not per_city:
            print(f"跳过 {city}（无数据）")
            continue
        (out / f"{city}.json").write_text(
            json.dumps(per_city, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
        )
        payloads[city] = per_city
        n = sum(len(v["points"]) for v in per_city.values())
        total_points += n
        index_cities.append(
            {
                "city": city,
                "province": provinces.get(city, ""),
                "pinyin": py_full,
                "py_initials": py_init,
                "hours": sorted(int(k) for k in per_city),
                "points": n,
                "center": center,
            }
        )
        print(f"✔ {city}：{len(per_city)} 档 / {n} 点")

    # data_version 用「到分钟」的时间戳：单调可比较，客户端直接按字符串比大小。
    # schema 是数据结构版本，未来改 JSON 结构时必须升它，否则旧 APK 会拉到
    # 自己解析不了的数据 —— 客户端见到陌生的 schema 会直接拒收。
    finished_at = time.time()
    if not data_version:
        data_version = time.strftime("%Y%m%d%H%M", time.localtime(finished_at))
    index = {
        "schema": SCHEMA,
        "data_version": data_version,
        "generated_at": time.strftime("%Y-%m-%d %H:%M", time.localtime(finished_at)),
        "note": "静态只读数据：移动端用，不含实时抓取",
        "cities": index_cities,
    }
    (out / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    size_mb = sum(f.stat().st_size for f in out.glob("*.json")) / 1048576
    print(f"\n完成：{len(index_cities)} 城 / {total_points} 点 / {size_mb:.1f} MB → {out}")

    if bundle_path is not None:
        bundle = {
            "schema": SCHEMA,
            "data_version": data_version,
            "generated_at": index["generated_at"],
            "city_count": len(index_cities),
            "points": total_points,
            "index": index,
            "cities": payloads,
        }
        bundle_path.parent.mkdir(parents=True, exist_ok=True)
        bundle_path.write_text(
            json.dumps(bundle, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
        )
        print(
            f"整包：{bundle_path.name} "
            f"{bundle_path.stat().st_size / 1048576:.2f} MB / 版本 {data_version} → {bundle_path}"
        )

    await client.close()
    cache.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "frontend" / "public" / "static-data"))
    ap.add_argument("--hours", default="1,2,3,4,5")
    ap.add_argument(
        "--min-lines",
        type=int,
        default=10,
        help="单城「各档位里最多的那档」少于多少站就不导出（默认 10，避免把残包发出去）",
    )
    ap.add_argument("--cities", default="", help="逗号分隔，默认用 build_queue 的队列")
    ap.add_argument(
        "--bundle",
        default="",
        help="额外输出一个整包 JSON（index + 全部城市），供移动端「数据更新」下载",
    )
    ap.add_argument("--data-version", default="", help="覆盖整包版本号，默认取导出完成的分钟时间戳")
    args = ap.parse_args()

    hours = [int(x) for x in args.hours.split(",") if x.strip()]
    cities = [c.strip() for c in args.cities.split(",") if c.strip()] or QUEUE
    bundle = Path(args.bundle) if args.bundle else None
    asyncio.run(run(cities, hours, Path(args.out), args.min_lines, bundle, args.data_version))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
