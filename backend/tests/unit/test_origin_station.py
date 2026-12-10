"""出发代表站挑选 与 队列"跑满"标记的测试。

两件事都会悄悄把数据跑废：
  1. 代表站选到次站（石家庄北、兰州东…），整城的高铁线路被砍掉一大半；
  2. 低覆盖城市够不到阈值，队列每轮重复挑它，100% 命中缓存、白耗一轮。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.crawler.client import TwelveClient
from app.repos.cache_repo import CacheRepo
from app.repos.station_repo import get_station_repo
from app.services import reach_service as rs

DATA = Path(__file__).resolve().parents[2] / "data"


def _settings(**kwargs) -> Settings:
    base = dict(rate_per_sec=10.0, max_concurrency=1, data_dir=DATA)
    base.update(kwargs)
    return Settings(**base)


def _service(tmp_path: Path):
    settings = _settings()
    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(tmp_path / "o.db")
    return settings, repo, cache, rs.ReachService(settings, repo, cache, TwelveClient(settings))


def test_probe_stores_train_count_not_just_bool(tmp_path: Path):
    """探测结果要能区分"有 3 趟"和"有 30 趟"，否则选站还是靠猜。"""
    cache = CacheRepo(tmp_path / "probe.db")
    date = "2026-12-10"

    cache.put_probe("VVP", date, 3)
    cache.put_probe("SJP", date, 30)
    cache.put_probe("XXX", date, False)

    assert cache.get_probe_count("VVP", date) == 3
    assert cache.get_probe_count("SJP", date) == 30
    assert cache.get_probe_count("XXX", date) == 0
    assert cache.get_probe_count("NONE", date) is None
    # 保留下来的布尔接口（get_probe）语义不能变，仍在被外部/脚本复用
    assert cache.get_probe("VVP", date) is True
    assert cache.get_probe("XXX", date) is False
    cache.close()


def test_origin_picks_station_with_most_departures_in_city(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """按「全城发车里谁最多」选站。

    12306 会把出发站扩展成整座城市：拿石家庄北查，返回的仍是全城车次
    （实测 150 趟里 127 趟的出发站是石家庄站）。所以不能比"哪个站查得多"，
    要比"同一份响应里，哪个站发的车多"。
    """
    settings, repo, cache, service = _service(tmp_path)
    city = repo.resolve_city("石家庄")

    # 石家庄北 只发 6 趟，石家庄站发 131 趟，正定机场 12 趟
    share = {"VVP": 6, "SJP": 131, "ZHP": 12}

    async def fake_get_od(from_code: str, to_code: str, travel_date: str):
        return (("city-wide",), None, False)

    def fake_parse(raw):
        out = []
        for code, n in share.items():
            out += [SimpleNamespace(is_hsr=True, from_code=code) for _ in range(n)]
        return out

    monkeypatch.setattr(rs, "parse_result", fake_parse)
    monkeypatch.setattr(service, "_get_od", fake_get_od)

    picked = asyncio.run(service._pick_origin_stations(city, "2026-12-10"))

    assert [s.code for s in picked] == ["SJP"], f"应选全城发车最多的站，实际 {[s.name for s in picked]}"
    # 三个枢纽各查一次，计数是三次之和（同口径即可，绝对值不重要）
    assert cache.get_probe_count("SJP", "2026-12-10") == 131 * len(rs.PROBE_HUBS)
    assert cache.get_probe_count("VVP", "2026-12-10") == 6 * len(rs.PROBE_HUBS)
    cache.close()


def test_origin_falls_back_to_name_score_when_none_has_hsr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """一个站都探不出高铁时，仍需返回最像枢纽的那个，保证查询能继续。"""
    settings, repo, cache, service = _service(tmp_path)
    city = repo.resolve_city("石家庄")

    async def fake_get_od(from_code: str, to_code: str, travel_date: str):
        return ((from_code,), None, False)

    monkeypatch.setattr(rs, "parse_result", lambda raw: [])
    monkeypatch.setattr(service, "_get_od", fake_get_od)

    picked = asyncio.run(service._pick_origin_stations(city, "2026-12-10"))
    assert len(picked) == 1
    assert picked[0].name.startswith("石家庄")
    cache.close()


def test_city_done_mark_roundtrip(tmp_path: Path):
    cache = CacheRepo(tmp_path / "done.db")
    cache.mark_city_done("哈尔滨")
    assert cache.done_cities() == {"哈尔滨"}
    assert cache.clear_city_done("哈尔滨") == 1
    assert cache.done_cities() == set()
    cache.close()


def test_queue_skips_city_that_has_run_dry():
    """跑满的城市（哈尔滨 70 组 < 阈值）不该再被队列挑中。"""
    from scripts.build_queue import QUEUE, pick

    counts = {f"{c}市": 120 for c in QUEUE}
    counts["哈尔滨市"] = 71  # 唯一未达标，但已达地理上限

    assert pick(counts, 110) == "哈尔滨"
    assert pick(counts, 110, {"哈尔滨"}) is None
