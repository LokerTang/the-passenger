"""冷启动队列：每次运行自动挑"当前数据最薄"的一座城市，跑一轮就收工。

配合定时任务使用，例如每 3 小时跑一次 —— 一天 8 轮、约 1000 次请求，
和一个人正常刷票的量级差不多，不会把 IP 跑废。

  python backend/scripts/build_queue.py            # 跑一轮
  python backend/scripts/build_queue.py --dry-run   # 只说要跑哪座城市
  python backend/scripts/build_queue.py --skip 乌鲁木齐,银川,西宁,海口,拉萨
                                                    # 先把远西放一边，补深省会枢纽
  python backend/scripts/build_queue.py --by points --threshold 300 \
      --skip 乌鲁木齐,银川,西宁,海口,拉萨
                                                    # 按「导出点数」挑最薄的一座
                                                    # （行数只说明查过，点数才是
                                                    #   手机上看得到 —— 见 docs/数据采集与限速策略.md）

**空城会自动跳下一座**：有些城市候选线路已经全查过、点数低是因为地理天花板
（昆明 57 组候选、3 小时只到 14 站），再跑只是 100% 命中缓存。build_snapshot
遇到这种情况退出码为 7（0 请求、不记冷却），本脚本会换下一座继续，最多试
--max-cities 座（默认 3）。所以一轮定时任务的实际产出是「找到第一座真的有待查
线路的城市并跑完」。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.core.script_settings import script_settings  # noqa: E402
from app.repos.cache_repo import CacheRepo  # noqa: E402
from app.repos.station_repo import get_station_repo  # noqa: E402

# 优先覆盖的城市：先高频出发城市与省会（用户最可能先查自己所在的城市），再往其余铺
QUEUE = [
    # 首页默认城市与快捷入口，必须最优先覆盖（曾漏掉深圳/北京，移动端一打开就查不到）
    "深圳",
    "北京",
    "上海",
    "杭州",
    "成都",
    "武汉",
    "南京",
    "西安",
    "重庆",
    "长沙",
    "郑州",
    "天津",
    "青岛",
    "厦门",
    "昆明",
    "福州",
    "广州",
    "合肥",
    "济南",
    "南宁",
    "贵阳",
    "南昌",
    "石家庄",
    "太原",
    "兰州",
    "哈尔滨",
    "长春",
    "沈阳",
    "海口",
    "乌鲁木齐",
    "呼和浩特",
    "银川",
    "西宁",
    "拉萨",
]


def coverage() -> dict[str, int]:
    settings = script_settings()
    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(settings.db_path)
    counts: dict[str, int] = defaultdict(int)
    import sqlite3

    con = sqlite3.connect(settings.db_path)
    try:
        for (code,) in con.execute("SELECT from_code FROM od_cache"):
            st = repo.get(code)
            if st:
                counts[st.city] += 1
    finally:
        con.close()
        cache.close()
    return counts


def exported_points() -> dict[str, int]:
    """各城在静态包里的导出点数（手机端真正能看到的站数）。

    为什么不让 build_queue 继续只用 OD 行数：青岛一轮把行数从 109 补到 164，
    导出点数 183 一个没变（补的全是 3 小时够不到的普速方向）；郑州 122→213 行
    则真的 +112 点。行数只说明查过，点数才是覆盖。
    """
    import json

    index = BACKEND.parent / "frontend" / "public" / "static-data" / "index.json"
    if not index.exists():
        return {}
    try:
        cities = json.loads(index.read_text(encoding="utf-8")).get("cities", [])
    except ValueError:
        return {}
    return {str(c.get("city")): int(c.get("points") or 0) for c in cities}


def done_cities() -> set[str]:
    """已经被标记「跑满」的城市：可达线路全部查完，线路数不会再涨。"""
    cache = CacheRepo(script_settings().db_path)
    try:
        return cache.done_cities()
    finally:
        cache.close()


def clear_done(city: str) -> int:
    cache = CacheRepo(script_settings().db_path)
    try:
        return cache.clear_city_done(city)
    finally:
        cache.close()


def freshness() -> dict[str, int]:
    """各城数据的参考日期，做成 yyyymmdd 整数：**越小越旧**。

    为什么需要这个口径：覆盖广度已经到顶了 —— 昆明/呼和浩特/沈阳连着一轮只差
    个位数条线路（0~2 次请求）。库存的问题不再是「站不够多」，而是「车次太旧」：
    默认查询日期是明天，而 `cache_reuse_days` 原来放 30 天，于是每轮都在复用
    一两周前的时刻表，导出 reference_date 停在 12-07、而当天已经是 12-14。

    按这个排，每轮刷的是「数据最旧」的那座城，而不是「站最少」的那座。
    """
    import json

    out: dict[str, int] = {}
    folder = BACKEND.parent / "frontend" / "public" / "static-data"
    for f in folder.glob("*.json"):
        if f.name == "index.json":
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        # 取 3 小时档：界面默认档位，也是用户最常看的那一档。
        # v16 起各档由同一批车次派生，reference_date 五档一致；缺 3 档时回退 5 档。
        ref = str(
            (data.get("3") or data.get("5") or {}).get("reference_date") or ""
        )
        digits = ref.replace("-", "")
        if len(digits) == 8 and digits.isdigit():
            out[f.stem] = int(digits)
    return out


def describe(city: str, counts: dict[str, int], by: str) -> str:
    """打印这一城的当前状态，三种口径说法不一样。"""
    if by == "freshness":
        v = counts.get(city)
        if not v:
            return "参考日期未知"
        s = str(v)
        return f"数据参考 {s[:4]}-{s[4:6]}-{s[6:]}"
    unit = "点" if by == "points" else "条线路"
    hit = sum(x for k, x in counts.items() if k.startswith(city))
    return f"当前 {hit} {unit}"


def pick(counts: dict[str, int], threshold: int, skip: set[str] | None = None) -> str | None:
    """挑下一座城市：优先**完全没覆盖**的城市，其次覆盖最少的。

    早先按 QUEUE 顺序返回第一座未达阈值的城市，结果会先把已有城市从 90 补到
    110，迟迟轮不到零记录的新城——目标是"铺开 30 城"时这条路走不通。
    改为按覆盖量升序（同量再按 QUEUE 顺序），零记录城市自然最先跑。

    skip 是"已经跑满"的城市（可达线路全部查完，只是总量到不了阈值）：
    它们的线路数再也不会涨，放进候选里只会让队列反复空跑。
    """
    skip = skip or set()
    candidates: list[tuple[int, int, str]] = []
    for idx, city in enumerate(QUEUE):
        if city in skip:
            continue
        hit = sum(v for k, v in counts.items() if k.startswith(city))
        if hit < threshold:
            candidates.append((hit, idx, city))
    if not candidates:
        return None
    candidates.sort(key=lambda x: (x[0], x[1]))
    return candidates[0][2]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--threshold", type=int, default=110, help="少于多少条线路算「还没跑够」")
    ap.add_argument("--budget", type=int, default=120)
    ap.add_argument("--hours", type=float, default=5.0,
                    help="传给 build_snapshot 的档位（默认 5 小时；抓取始终扫 5 小时档）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--max-cities",
        type=int,
        default=3,
        help="一轮最多试几座城市。空城（候选线路已查完）会自动换下一座，"
        "每次不占冷却，但也是几十秒的往返；默认 3",
    )
    ap.add_argument(
        "--by",
        choices=("rows", "points", "freshness"),
        default="rows",
        help="按什么挑城市：rows=OD 行数（旧行为），points=导出点数（用户看到的覆盖），"
        "freshness=数据参考日期最旧（刷新车次；不看 done 标记）",
    )
    ap.add_argument("--forget", default="", help="逗号分隔，清掉这些城市的「已跑满」标记，让它们重新进队列")
    ap.add_argument(
        "--skip",
        default="",
        help="逗号分隔，这次先跳过这些城市。用途：远西城市（乌鲁木齐/银川/西宁/海口/拉萨）"
        "3 小时可达线路天然只有个位数，导出时本来就会被跳过（<10 站），不值得排在枢纽前面；"
        "先把卡在 120 条档的省会补深",
    )
    args = ap.parse_args()

    if args.forget:
        forget = [c.strip() for c in args.forget.replace("，", ",").split(",") if c.strip()]
        touched = sum(clear_done(c) for c in forget)
        print(f"已清除 {touched} 个「已跑满」标记：{'、'.join(forget)}")

    counts = coverage()
    by = args.by
    threshold = args.threshold
    if by == "points":
        points = exported_points()
        if not points:
            print("没有 static-data/index.json，先跑 export_static.py 才能按点数挑")
            return 1
        # 队列里没被导出的城市（远西那几座）记 0 点；用 --skip 排除它们，
        # 否则会被当成"最薄"反复选中
        counts = {city: points.get(city) for city in QUEUE if city in points}
    elif by == "freshness":
        fresh = freshness()
        if not fresh:
            print("没有 static-data/*.json，先跑 export_static.py 才能按新鲜度挑")
            return 1
        counts = fresh
        # 日期当阈值没意义（全部视为「都需要刷」）；没过导出的城市（远西五城）
        # 不参与，否则它们的 0 会被 pick 当成「最旧」
        threshold = 99_999_999
    done = done_cities()
    manual_skip = {c.strip() for c in args.skip.replace("，", ",").split(",") if c.strip()}
    if by == "freshness":
        # 「候选线路查完」和「车次够不够新」是两个维度：一座城可能早就查满了，
        # 但数据是一周前的 —— 那正该重抓。所以这个口径下不看 done 标记。
        done = {c for c in dict.fromkeys(QUEUE) if c not in counts} | manual_skip
    if manual_skip:
        print(f"本轮跳过：{'、'.join(sorted(manual_skip))}")
    city = pick(counts, threshold, done | manual_skip)
    if city is None:
        print(f"队列里的城市都已达到阈值或已跑满（跑满 {len(done)} 座），没有要跑的了")
        return 0

    tried: list[str] = []
    blocked_this_round = set(manual_skip)
    while True:
        print(f"下一座：{city}（{describe(city, counts, by)}）" + (f"（已试 {len(tried)} 座空城）" if tried else ""))

        if args.dry_run:
            return 0

        cmd = [
            sys.executable,
            str(BACKEND / "scripts" / "build_snapshot.py"),
            "--cities",
            city,
            "--hours",
            str(args.hours),
            "--budget",
            str(args.budget),
        ]
        proc = subprocess.run(cmd, cwd=str(BACKEND.parent))
        if proc.returncode != 7:
            return proc.returncode

        # 7 = 这座城市的候选线路已经全部查过（0 请求、不占冷却）。换下一座。
        tried.append(city)
        blocked_this_round.add(city)
        if len(tried) >= args.max_cities:
            print(
                f"连着试了 {'、'.join(tried)}，都没有待查线路，本轮收工。"
                f"这些城 5 小时可达方向天然就少（或候选线路已全部查完），不是抓漏了。",
            )
            return 0
        city = pick(counts, threshold, done | blocked_this_round)
        if city is None:
            print(f"连着试了 {'、'.join(tried)}，队列里再没有可推进的城市了")
            return 0


if __name__ == "__main__":
    sys.exit(main())
