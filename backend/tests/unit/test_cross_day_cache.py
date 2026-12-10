"""跨日复用的测试。

守的是一个会直接毁掉体验的问题：OD 缓存原本按日期做 key，
用户第二天打开、日期一变就全部失效，触发整城重抓 —— 又慢又必定撞风控。
时刻表一周都不变，没理由每天重来。
"""

from __future__ import annotations

from pathlib import Path

from app.repos.cache_repo import CacheRepo


def test_nearby_hit_within_window(tmp_path: Path):
    c = CacheRepo(tmp_path / "a.db")
    c.put_od("IOQ", "IZQ", "2026-12-05", ["t1", "t2"])
    c.close()

    c = CacheRepo(tmp_path / "a.db")
    hit = c.get_od_nearby("IOQ", "IZQ", "2026-12-07", 10)
    assert hit is not None
    payload, date = hit
    assert payload == ["t1", "t2"]
    assert date == "2026-12-05", "应回退到最近的可用日期"
    c.close()


def test_nearby_miss_outside_window(tmp_path: Path):
    c = CacheRepo(tmp_path / "b.db")
    c.put_od("IOQ", "IZQ", "2026-11-01", ["old"])
    hit = c.get_od_nearby("IOQ", "IZQ", "2026-12-05", 10)
    assert hit is None, f"超出复用窗口不应命中：{hit}"
    c.close()


def test_nearby_picks_closest_date(tmp_path: Path):
    c = CacheRepo(tmp_path / "c.db")
    c.put_od("IOQ", "IZQ", "2026-12-01", ["far"])
    c.put_od("IOQ", "IZQ", "2026-12-06", ["near"])
    hit = c.get_od_nearby("IOQ", "IZQ", "2026-12-05", 10)
    assert hit is not None and hit[0] == ["near"], "应优先取日期最接近的一天"
    c.close()


def test_nearby_disabled_when_zero(tmp_path: Path):
    c = CacheRepo(tmp_path / "d.db")
    c.put_od("IOQ", "IZQ", "2026-12-05", ["t"])
    assert c.get_od_nearby("IOQ", "IZQ", "2026-12-05", 0) is None
    c.close()


def test_probe_reused_across_dates(tmp_path: Path):
    c = CacheRepo(tmp_path / "e.db")
    c.put_probe("IOQ", "2026-12-05", True)
    assert c.get_probe("IOQ", "2026-12-08", 10) is True, "探测结果应跨日复用"
    assert c.get_probe("IOQ", "2026-12-30", 10) is None, "超出窗口应重新探测"
    c.close()


def test_representative_station_is_sticky(tmp_path: Path):
    """代表站一旦选定就要粘住，否则每轮学到新站就换站、缓存键全变。"""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.core.config import Settings
    from app.repos.station_repo import get_station_repo
    from app.crawler.client import TwelveClient
    from app.services.reach_service import ReachService

    data = Path(__file__).resolve().parents[2] / "data"
    settings = Settings(rate_per_sec=10.0, data_dir=data)
    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(tmp_path / "rep.db")
    service = ReachService(settings, repo, cache, TwelveClient(settings))

    city = repo.resolve_city("深圳")
    origin = repo.get("IOQ")
    first = [d.code for _, d, _ in service._build_pairs(city, [origin], 180)]

    # 假装这轮学到了很多新的高铁站
    cache.mark_hsr(first[:5], True)
    second = [d.code for _, d, _ in service._build_pairs(city, [origin], 180)]

    assert first == second, "代表站发生漂移，会导致缓存全部失效"
    cache.close()
