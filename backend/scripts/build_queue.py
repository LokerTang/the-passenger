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
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.core.config import Settings  # noqa: E402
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
    settings = Settings()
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
    cache = CacheRepo(Settings().db_path)
    try:
        return cache.done_cities()
    finally:
        cache.close()


def clear_done(city: str) -> int:
    cache = CacheRepo(Settings().db_path)
    try:
        return cache.clear_city_done(city)
    finally:
        cache.close()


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
    ap.add_argument("--hours", type=float, default=3.0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--by",
        choices=("rows", "points"),
        default="rows",
        help="按什么挑城市：rows=OD 行数（旧行为），points=导出点数（更贴近用户看到的覆盖）",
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
    by_points = args.by == "points"
    if by_points:
        points = exported_points()
        if not points:
            print("没有 static-data/index.json，先跑 export_static.py 才能按点数挑")
            return 1
        # 队列里没被导出的城市（远西那几座）记 0 点；用 --skip 排除它们，
        # 否则会被当成"最薄"反复选中
        counts = {city: points.get(city) for city in QUEUE if city in points}
    done = done_cities()
    manual_skip = {c.strip() for c in args.skip.replace("，", ",").split(",") if c.strip()}
    if manual_skip:
        print(f"本轮跳过：{'、'.join(sorted(manual_skip))}")
    city = pick(counts, args.threshold, done | manual_skip)
    if city is None:
        print(f"队列里的城市都已达到阈值或已跑满（跑满 {len(done)} 座），没有要跑的了")
        return 0

    hit = sum(v for k, v in counts.items() if k.startswith(city))
    unit = "点" if by_points else "条线路"
    print(f"下一座：{city}（当前 {hit} {unit}）")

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
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
