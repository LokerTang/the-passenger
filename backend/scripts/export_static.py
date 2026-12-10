"""导出静态只读数据，供移动端（APK）使用。

移动端没有 Python 后端，也不联网抓取。做法是把「城市 × 1–5 小时」的可达结果
离线预计算好，压成 JSON 打进 APK，前端直读。

用法：
  python backend/scripts/export_static.py                      # 导出到 frontend/public/static-data
  python backend/scripts/export_static.py --out dist-data      # 自定义输出目录
  python backend/scripts/export_static.py --hours 3,5          # 只导部分档位
  python backend/scripts/export_static.py --min-lines 60       # 数据太薄的城市跳过

产物：
  静态目录/index.json          —— 城市清单 + 元信息（版本、生成时间）
  静态目录/<city>.json         —— 单城的 { "3": <结果>, "5": <结果> }

离线模式即可运行（只读本地缓存，不碰 12306）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

from app.core.config import Settings  # noqa: E402
from app.repos.cache_repo import CacheRepo  # noqa: E402
from app.repos.station_repo import get_station_repo  # noqa: E402
from app.crawler.client import TwelveClient  # noqa: E402
from app.services.reach_service import ReachService  # noqa: E402
from build_queue import QUEUE  # noqa: E402

# 移动端只需要展示用的字段，砍掉 isochrones / 每趟车明细等体积大头
POINT_KEYS = ("name", "place", "city", "province", "lng", "lat", "minutes", "price", "trains")
STATION_KEYS = ("station", "code", "city", "county", "province", "minutes", "price",
                "discount", "train_count", "first_dep", "last_dep")
COUNTY_KEYS = ("county", "minutes", "price", "station_count")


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
    return {
        "points": points,
        "groups": groups,
        "reference_date": query.get("reference_date") or stats.get("reference_date"),
        "county_count": stats.get("county_count"),
        "station_count": stats.get("station_count"),
    }


async def run(cities: list[str], hours: list[int], out: Path, min_lines: int) -> None:
    settings = Settings()
    settings.offline = True  # 只读缓存，绝不联网
    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(settings.db_path)
    client = TwelveClient(settings)
    svc = ReachService(settings, repo, cache, client)

    async def noop(_evt: dict) -> None:
        return None

    out.mkdir(parents=True, exist_ok=True)
    index_cities = []
    total_points = 0

    for city in cities:
        per_city: dict[str, dict] = {}
        lines = 0
        center = None
        for h in hours:
            try:
                res = await svc.search(city, h * 60, None, ["G", "D", "C"], False, noop)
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
        n = sum(len(v["points"]) for v in per_city.values())
        total_points += n
        index_cities.append(
            {
                "city": city,
                "hours": sorted(int(k) for k in per_city),
                "points": n,
                "center": center,
            }
        )
        print(f"✔ {city}：{len(per_city)} 档 / {n} 点")

    index = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M"),
        "note": "静态只读数据：移动端用，不含实时抓取",
        "cities": index_cities,
    }
    (out / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    size_mb = sum(f.stat().st_size for f in out.glob("*.json")) / 1048576
    print(f"\n完成：{len(index_cities)} 城 / {total_points} 点 / {size_mb:.1f} MB → {out}")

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
    args = ap.parse_args()

    hours = [int(x) for x in args.hours.split(",") if x.strip()]
    cities = [c.strip() for c in args.cities.split(",") if c.strip()] or QUEUE
    asyncio.run(run(cities, hours, Path(args.out), args.min_lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
