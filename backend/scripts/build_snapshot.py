"""冷启动快照构建：慢速、可续、可中断。

为什么单独一个脚本：12306 的拦截是 IP 级的，一次几百个请求必然踩线。
所以"全量数据"不能靠用户点一次搜索来跑，而要在后台按很低的速度慢慢攒，
攒完打包成 snapshot.db 随程序分发，用户第一次打开就能秒出结果。

用法：
  python backend/scripts/build_snapshot.py --city 深圳 --hours 3
  python backend/scripts/build_snapshot.py --city 广州 --hours 3 --rate 0.3 --limit 500

重复执行会自动跳过已缓存的线路（断点续传）。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import Settings  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402
from app.crawler.client import TwelveClient  # noqa: E402
from app.repos.cache_repo import CacheRepo  # noqa: E402
from app.repos.station_repo import get_station_repo  # noqa: E402
from app.services.reach_service import ReachService  # noqa: E402


async def build(city: str, minutes: int, rate: float, limit: int, export: bool) -> None:
    settings = Settings(
        rate_per_sec=rate,
        burst_size=20,
        pause_seconds=45,
        max_candidates=limit,
        max_concurrency=1,
    )

    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(settings.db_path)
    client = TwelveClient(settings)
    service = ReachService(settings, repo, cache, client)

    async def emit(evt: dict) -> None:
        if evt.get("phase") in ("querying",) and evt.get("done", 0) % 20 == 0:
            print(f"  {evt.get('message')}", flush=True)
        elif evt.get("phase") in ("origin", "blocked", "done", "failed"):
            print(f"  [{evt.get('phase')}] {evt.get('message', '')}", flush=True)

    print(f"开始构建 {city} {minutes} 分钟内的可达数据（rate={rate}/s, limit={limit}）", flush=True)
    t0 = time.time()
    result = await service.search(city, minutes, None, ["G", "D", "C"], True, emit)
    elapsed = time.time() - t0

    stats = result.get("stats", {})
    print(
        f"\n完成：{stats.get('station_count')} 个车站 / {stats.get('county_count')} 个县区，"
        f"查询 {stats.get('queried')} 条线路（缓存命中 {stats.get('cache_hits')}），"
        f"耗时 {elapsed / 60:.1f} 分钟"
    )
    if stats.get("blocked"):
        print("注意：本次被限流中断，已获取的部分仍然有效，可稍后重跑续传。")

    if export:
        target = settings.data_dir / "snapshot.db"
        cache.export_snapshot(target)
        print(f"快照已导出：{target} ({target.stat().st_size / 1024:.0f} KB)")

    await client.close()
    cache.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--city", default="深圳")
    ap.add_argument("--hours", type=float, default=3.0)
    ap.add_argument("--rate", type=float, default=0.35, help="每秒请求数，宁小勿大")
    ap.add_argument("--limit", type=int, default=450, help="候选站上限")
    ap.add_argument("--no-export", action="store_true")
    args = ap.parse_args()

    setup_logging("WARNING")
    asyncio.run(build(args.city, round(args.hours * 60), args.rate, args.limit, not args.no_export))


if __name__ == "__main__":
    main()
