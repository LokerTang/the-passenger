"""离线导出的入口站必须跟抓取时一致。

踩过的坑：`_pick_origin_stations` 把 `offline` 的短路写在最前面，静态导出
（offline=True）就跳过了「缓存优先」，按站名选了重庆北 —— 而抓取数据都在
重庆西（372 条 vs 74 条）。261 条线路里 192 条离线未命中，5 小时从 74 站
掉到 63 站，还出现 4h 有、5h 没有的站。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from app.core.config import Settings
from app.crawler.client import TwelveClient
from app.repos.cache_repo import CacheRepo
from app.repos.station_repo import get_station_repo
from app.services.reach_service import ReachService

DATA = Path(__file__).resolve().parents[1] / "data"


def test_offline_origin_prefers_cached_station(tmp_path: Path):
    settings = Settings(offline=True, data_dir=DATA)
    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(tmp_path / "o.db")
    service = ReachService(settings, repo, cache, TwelveClient(settings))

    city = repo.resolve_city("重庆")
    assert city is not None
    # 重庆西（CXW）有历史数据，重庆北（CUW）没有；站名排序会把北排在前面
    for to in ("AOH", "BXP", "IZQ"):
        cache.put_od("CXW", to, "2026-12-11", ["x"])

    picked = asyncio.run(service._pick_origin_stations(city, "2026-12-11"))

    assert [s.code for s in picked] == ["CXW"], f"离线导出应沿用有缓存的重庆西，实际 {[s.name for s in picked]}"
    cache.close()
