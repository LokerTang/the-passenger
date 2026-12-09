"""探测口径的两个坑：旧缓存必须重探，趟数必须跨枢纽可比。

这两条任一失效，选站会重新退化成「按站名猜北/南/东/西」，
石家庄、兰州、哈尔滨、长春 会再次选到次站，整城线路被砍掉一大截。
"""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.crawler.client import TwelveClient
from app.repos.cache_repo import PROBE_VER, CacheRepo
from app.repos.station_repo import get_station_repo
from app.services import reach_service as rs

DATA = Path(__file__).resolve().parents[1] / "data"


def _service(tmp_path: Path):
    settings = Settings(rate_per_sec=10.0, max_concurrency=1, data_dir=DATA)
    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(tmp_path / "p.db")
    return repo, cache, rs.ReachService(settings, repo, cache, TwelveClient(settings))


def test_legacy_probe_row_is_treated_as_unprobed(tmp_path: Path):
    """老库里 has_hsr=1 是布尔而不是趟数，必须当"没探过"，否则所有站趟数都是 1。"""
    cache = CacheRepo(tmp_path / "legacy.db")
    date = "2026-12-10"
    # 模拟旧版本写入：没有版本号（默认为 0），值为 1
    with cache._lock, cache._conn:
        cache._conn.execute(
            "INSERT INTO probe_cache(code,travel_date,has_hsr,updated_at) VALUES(?,?,?,?)",
            ("SJP", date, 1, 0),
        )
    # 布尔接口仍要能读（供旧脚本使用），但计数接口应当拒绝旧口径
    assert cache.get_probe("SJP", date) is True
    assert cache.get_probe_count("SJP", date) is None

    # 按新口径写一次之后恢复可用
    cache.put_probe("SJP", date, 37)
    assert cache.get_probe_count("SJP", date) == 37
    assert cache._conn.execute("SELECT probe_ver FROM probe_cache WHERE code='SJP'").fetchone()[0] == PROBE_VER
    cache.close()


def test_probe_uses_one_city_wide_query_per_hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """一次城市级查询就能量出全城各站发车量，不必给每个站单独探测。

    12306 会把出发站扩展成整座城市，所以用任意一个站查，返回里都带着
    其他站的车次。旧实现给每个候选站分别查 3 个枢纽（最多 12 次请求），
    既慢又因为"命中第一个枢纽就 break"导致各站数字不可比。
    """
    repo, cache, service = _service(tmp_path)
    city = repo.resolve_city("石家庄")

    calls: list[tuple[str, str]] = []
    share = {"SJP": 131, "VVP": 6, "ZHP": 12}

    async def fake_get_od(from_code: str, to_code: str, travel_date: str):
        calls.append((from_code, to_code))
        return (("city-wide",), None, False)

    def fake_parse(raw):
        out = []
        for code, n in share.items():
            out += [SimpleNamespace(is_hsr=True, from_code=code) for _ in range(n)]
        return out

    monkeypatch.setattr(rs, "parse_result", fake_parse)
    monkeypatch.setattr(service, "_get_od", fake_get_od)

    picked = asyncio.run(service._pick_origin_stations(city, "2026-12-10"))

    assert picked[0].code == "SJP"
    # 只查 PROBE_HUBS 那么多次，而不是"候选站数 × 枢纽数"
    assert len(calls) == len(rs.PROBE_HUBS), f"探测请求数应等于枢纽数，实际 {calls}"
    # 全城各站的发车量都写进了缓存，下次直接命中
    assert cache.get_probe_count("SJP", "2026-12-10") == 131 * len(rs.PROBE_HUBS)
    assert cache.get_probe_count("VVP", "2026-12-10") == 6 * len(rs.PROBE_HUBS)
    cache.close()
