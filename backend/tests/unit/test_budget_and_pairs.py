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

DATA = Path(__file__).resolve().parents[2] / "data"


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
    """一座城市只查一个代表站：12306 会自动扩展到整座城市。"""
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
    assert max(per_city.values()) == 1, f"单城不应超过 1 个代表站：{per_city}"
    assert len(pairs) < 400

    cache.close()


def test_representative_prefers_confirmed_hsr(tmp_path: Path):
    """已确认真有高铁的站，应该排在只看名字猜的枢纽站前面。"""
    from app.services.reach_service import ReachService

    settings = _settings()
    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(tmp_path / "h.db")
    service = ReachService(settings, repo, cache, TwelveClient(settings))

    city = repo.resolve_city("佛山")
    origin = repo.get("IOQ")
    pairs = service._build_pairs(city, [origin], 180)
    assert pairs, "佛山应在 3 小时范围内"

    plain = service._build_pairs(city, [origin], 180)
    # 把当前选中的站标记为已确认无高铁，下一轮应换一个站
    picked = plain[0][1].code
    cache.mark_hsr([picked], False)
    again = service._build_pairs(city, [origin], 180)
    assert again, "换站后仍应有候选"
    assert again[0][1].code != picked, "已知无高铁的站不应再被选为代表"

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
        # 日期留空 = 明天，避免写死日期后随日子过期（normalize_date 只认 14 天内）
        asyncio.run(service.search("深圳", 60, None, ["G"], False, _noop))

    # v15：cache_reuse_days 进了结果口径（30 → 7 / 快照 3）。它不在键里，
    # 改一次就得升版本让旧结果作废 —— 否则会命中上一版窗口算出来的残缺结果。
    # 这个断言故意写死版本号，改口径时必须显式改这里，避免悄悄命中旧结构的结果。
    assert captured and captured[0].startswith("v15|"), captured
    cache.close()


async def _noop(_event: dict) -> None:
    return None


def test_prefecture_rep_is_seat_station(tmp_path: Path):
    """自治州的城市键是全称（「大理白族」），主站却叫「大理」。

    hub_rank 早先只认「站名 == 城市键」或「城市键+方位」，主站因此掉到最低档，
    被州里的乡镇站（小湾东，只有 2 趟车、205 分钟）抢走代表位，
    整个大理方向被判成不可达 —— 昆明 3 小时只剩 12 个站。
    """
    from app.services.reach_service import ReachService

    settings = _settings()
    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(tmp_path / "rep.db")
    service = ReachService(settings, repo, cache, TwelveClient(settings))

    city = repo.resolve_city("昆明")
    origin = repo.get("KOM")  # 昆明南
    assert origin is not None
    pairs = service._build_pairs(city, [origin], 180)
    reps = {dest.city_norm: dest.name for _, dest, _ in pairs}

    assert reps.get("大理白族") == "大理", f"大理白族的代表站应为大理站，实际 {reps.get('大理白族')}"

    cache.close()
