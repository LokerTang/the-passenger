"""入口站选定的边界条件（与 test_anchor_guard / test_origin_offline 互补）。

入口站是整条链路的起点：选错一个站，缓存键全部对不上，整座城市会静默
变成"一个站都到不了"。这组测试守四条还没被覆盖的规则：

  1. 有缓存时按**缓存量**选，而不是按探测趟数（贵阳北 125 条 vs 贵阳东 0 条）；
  2. 探测分布里混进**别的城市**的站时，不能拿来当代表站；
  3. 全城只有一个站时，不该要求"看见别的同城站"才认它；
  4. 探测被限流时，必须退回一个站，绝不能返回空列表。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.errors import UpstreamBlocked
from app.repos.station_repo import City
from app.services import reach_service as rs

from helpers import make_service


def test_cache_volume_beats_probe_count(tmp_path: Path):
    """贵阳北探测 37 趟、贵阳东 38 趟，但历史数据全在贵阳北 —— 必须按数据量选。

    纯按趟数会选到贵阳东，那一城的 125 条线路全部对不上，覆盖率直接归零。
    """
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    date = "2026-12-10"

    cache.put_probe("KQW", date, 37)
    cache.put_probe("KEW", date, 38)
    for i in range(5):
        cache.put_od("KQW", f"T{i:02d}", date, [])

    picked = asyncio.run(service._pick_origin_stations(city, date))

    assert [s.code for s in picked] == ["KQW"], f"应按缓存量选中贵阳北，实际 {[s.name for s in picked]}"
    cache.close()


def test_foreign_station_in_probe_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """12306 偶尔会把邻市车站混进响应。拿邻市站当入口，本城结果就是空的。"""
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("石家庄")

    async def fake_get_od(from_code: str, to_code: str, travel_date: str):
        return (("raw",), None, False)

    def fake_parse(_raw):
        return [SimpleNamespace(is_hsr=True, from_code="NKH") for _ in range(50)]

    monkeypatch.setattr(rs, "parse_result", fake_parse)
    monkeypatch.setattr(service, "_get_od", fake_get_od)

    picked = asyncio.run(service._pick_origin_stations(city, "2026-12-10"))

    assert len(picked) == 1
    assert picked[0].city_norm == city.short, f"不该选到邻市车站 {picked[0].name}"
    assert picked[0] in city.stations
    cache.close()


def test_single_station_city_accepts_itself(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """全城只有一个站时，"没看见别的同城站"不能当成入口无效。

    否则这类城市永远停在第一个候选、拿不到任何分布，下一步就是整城归零。
    """
    repo, cache, service = make_service(tmp_path)
    station = repo.get("VVP")  # 石家庄北
    assert station is not None
    city = City(
        name=station.city,
        province=station.province,
        adcode=station.city_adcode,
        lng=station.lng,
        lat=station.lat,
        stations=(station,),
    )

    calls: list[str] = []

    async def fake_get_od(from_code: str, to_code: str, travel_date: str):
        calls.append(from_code)
        return (("raw",), None, False)

    monkeypatch.setattr(
        rs, "parse_result", lambda _raw: [SimpleNamespace(is_hsr=True, from_code=station.code)]
    )
    monkeypatch.setattr(service, "_get_od", fake_get_od)

    picked = asyncio.run(service._pick_origin_stations(city, "2026-12-10"))

    assert [s.code for s in picked] == [station.code]
    # 探测一轮（每个枢纽一次）就够，不该继续换站重试
    assert len(calls) == len(rs.PROBE_HUBS), calls
    cache.close()


def test_blocked_probe_returns_a_station(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """被限流时拿不到分布，也要退回一个站让主流程继续走。

    返回空列表会让 `search` 直接抛「暂未探测到高铁站」——把一次限流
    变成"这座城市没有高铁"的错误结论。
    """
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("济南")

    async def fake_get_od(from_code: str, to_code: str, travel_date: str):
        raise UpstreamBlocked("blocked")

    monkeypatch.setattr(service, "_get_od", fake_get_od)

    picked = asyncio.run(service._pick_origin_stations(city, "2026-12-10"))

    assert len(picked) == 1, "限流时仍要返回一个入口站"
    cache.close()
