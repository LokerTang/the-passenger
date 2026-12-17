"""目的地侧键对齐：把「同城其它站」的响应迁到当前实际使用的目的地站键下。

背景：
    出发侧迁完后，仍有一批线路查不到缓存。原因不是没抓过，而是**目的地代表站
    也换过**：比如连云港当初用 UIH（连云港站）抓，现在 _build_pairs 选的是
    GYU（赣榆）；济南当初抓 UIH，现在要 GYU。

    12306 的目的地同样按城市扩展（实测：→佛山 与 →佛山西 返回的车次集合完全相同），
    所以 (origin, UIH) 的 payload 可以原样当作 (origin, GYU) 用。

    这里以 _build_pairs 当前选出的站为准，把同城其它站的数据迁过去，
    保证键与查询逻辑一致（反过来迁会和 city_rep 打架）。
"""

from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.script_settings import script_settings  # noqa: E402
from app.crawler.client import TwelveClient  # noqa: E402
from app.repos.cache_repo import CacheRepo  # noqa: E402
from app.repos.station_repo import get_station_repo  # noqa: E402
from app.services.reach_service import ReachService  # noqa: E402

CITIES: list[str] = []  # 留空表示从 od_cache 里自动取所有出发城市


async def run(db: Path, date: str, apply: bool) -> int:
    settings = script_settings()
    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(db)
    service = ReachService(settings, repo, cache, TwelveClient(settings))

    total = 0
    cities = CITIES
    if not cities:
        # 从库里实际抓过的出发站反推城市，确保覆盖所有有数据的方向。
        # 只处理 17 城时漏掉了大量「目的地代表站漂移」（武汉→天门南、黄石→阳新…）。
        codes = {r[0] for r in cache._conn.execute("SELECT DISTINCT from_code FROM od_cache")}
        names = {repo.get(c).city for c in codes if repo.get(c) is not None}
        cities = sorted(names)
        print(f"从库里发现 {len(cities)} 个城市")

    for name in cities:
        city = repo.resolve_city(name)
        if city is None:
            continue
        origins = await service._pick_origin_stations(city, date)
        if not origins:
            continue
        origin = origins[0]
        pairs = service._build_pairs(city, [origin], 180)

        recovered = 0
        for _, dest, _ in pairs:
            if cache.get_od_nearby(origin.code, dest.code, date, 30):
                continue
            # 同城其它站有这批数据？
            siblings = [st.code for st in (repo.resolve_city(dest.city) or city).stations]
            for alt in siblings:
                if alt == dest.code:
                    continue
                got = cache.get_od_nearby(origin.code, alt, date, 30)
                if not got:
                    continue
                if apply:
                    rows = cache._conn.execute(
                        "SELECT to_code, travel_date, payload, fetched_at FROM od_cache"
                        " WHERE from_code=? AND to_code=?",
                        (origin.code, alt),
                    ).fetchall()
                    with cache._lock, cache._conn:
                        cache._conn.executemany(
                            "INSERT OR IGNORE INTO od_cache"
                            "(from_code,to_code,travel_date,payload,fetched_at) VALUES(?,?,?,?,?)",
                            [
                                (origin.code, dest.code, r["travel_date"], r["payload"], r["fetched_at"])
                                for r in rows
                            ],
                        )
                recovered += 1
                break

        total += recovered
        print(f"  {name}: 入口 {origin.name}，可恢复 {recovered} 条")

    print(f"\n{'已写入' if apply else '预演'}：共恢复 {total} 条")
    cache.close()
    return total


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--date", default="2026-12-10")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    asyncio.run(run(Path(args.db), args.date, args.apply))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
