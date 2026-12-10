"""等时圈端到端集成测试：离线 + 空缓存也能产出等时圈（至少有出发城市本身那一圈）。"""

from __future__ import annotations

import pytest

import asyncio
from pathlib import Path

from app.core.config import Settings
from app.crawler.client import TwelveClient
from app.repos.cache_repo import CacheRepo
from app.repos.station_repo import get_station_repo
from app.services.reach_service import ReachService


def test_search_includes_isochrones_offline(tmp_path: Path):
    settings = Settings(
        offline=True,
        rate_per_sec=10.0,
        data_dir=Path(__file__).resolve().parents[2] / "data",
        max_pairs=40,
    )
    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(tmp_path / "iso.db")
    service = ReachService(settings, repo, cache, TwelveClient(settings))

    async def _noop(_e):
        return None

    result = asyncio.run(
        service.search(
            origin="深圳",
            max_minutes=180,
            # 不能写死日期：normalize_date 只接受「今天起 14 天内」，写死会随日子过期
            date=None,
            train_types=["G", "D", "C"],
            force_refresh=False,
            emit=_noop,
        )
    )

    assert "isochrones" in result, "结果必须包含等时圈"
    iso = result["isochrones"]
    assert iso, "离线空缓存下，等时圈至少要有出发城市本身那一圈"
    assert all("minutes" in b and "rings" in b for b in iso)
    # 出发城市自身（0 分钟）在 60 分钟档位内，应能形成一个闭合环
    band60 = next((b for b in iso if b["minutes"] == 60), None)
    assert band60 is not None and band60["rings"], "60 分钟档位应有出发城市的环"
    cache.close()
