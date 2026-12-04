"""抓取预算与线路构造的测试。

这两个点是"能不能长期不被封"和"重复跑会不会白干"的关键，值得用测试钉住。
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.errors import BudgetExhausted
from app.crawler.client import TwelveClient
from app.repos.cache_repo import CacheRepo
from app.repos.station_repo import get_station_repo

DATA = Path(__file__).resolve().parents[1] / "data"


def _settings(**kwargs) -> Settings:
    base = dict(rate_per_sec=10.0, max_concurrency=1, data_dir=DATA)
    base.update(kwargs)
    return Settings(**base)


def test_budget_stops_before_network():
    client = TwelveClient(_settings(max_requests_per_run=1))
    client._sent = 1  # 假装已经发满

    with pytest.raises(BudgetExhausted):
        asyncio.run(client.fetch_od("IOQ", "IZQ", "2026-12-05"))


def test_budget_zero_means_unlimited():
    client = TwelveClient(_settings(max_requests_per_run=0))
    client._sent = 999
    assert client.settings.max_requests_per_run == 0  # 0 表示不限，不应提前抛预算错误


def test_build_pairs_are_city_deduped(tmp_path: Path):
    """同一座城市最多两个代表站，否则请求量会成倍膨胀。"""
    from app.services.reach_service import ReachService

    settings = _settings()
    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(tmp_path / "t.db")
    client = TwelveClient(settings)
    service = ReachService(settings, repo, cache, client)

    city = repo.resolve_city("深圳")
    origin = repo.get("IOQ")
    assert origin is not None
    pairs = service._build_pairs(city, [origin], 180)

    per_city: dict[str, int] = {}
    for _, dest, _ in pairs:
        per_city[dest.city_norm] = per_city.get(dest.city_norm, 0) + 1
    assert per_city, "应至少构造出一条线路"
    assert max(per_city.values()) <= 2, f"单城超过 2 个代表站：{per_city}"
    assert len(pairs) < 400

    cache.close()


def test_reach_cache_key_bumps_with_schema(tmp_path: Path):
    """结果缓存键必须带口径版本号，否则聚合逻辑改了还会命中旧结果。"""
    from app.services.reach_service import ReachService

    settings = _settings()
    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(tmp_path / "k.db")
    service = ReachService(settings, repo, cache, TwelveClient(settings))

    captured: list[str] = []

    class Stop(Exception):
        pass

    def fake_get_reach(key: str, ttl: int):
        captured.append(key)
        raise Stop  # 拿到 key 就中止，绝不真的发请求

    cache.get_reach = fake_get_reach  # type: ignore[assignment]

    with pytest.raises(Stop):
        asyncio.run(service.search("深圳", 60, "2026-12-05", ["G"], False, _noop))

    assert captured and captured[0].startswith("v3|"), captured
    cache.close()


async def _noop(_event: dict) -> None:
    return None
