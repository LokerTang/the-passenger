"""车站仓储测试：验证"时长 → 候选站"的单调性与归属解析。"""

from __future__ import annotations

from pathlib import Path

from app.repos.station_repo import StationRepo

DATA = Path(__file__).resolve().parents[1] / "data"


def repo() -> StationRepo:
    return StationRepo(DATA)


def test_dataset_loads():
    r = repo()
    assert r.size > 3000
    assert len(r.all_cities()) > 300


def test_candidate_radius_grows_with_time():
    r = repo()
    city = r.resolve_city("深圳")
    counts = [len(r.candidates(city, m, 210, 1.3, 5000)) for m in (60, 120, 180, 240)]
    assert counts == sorted(counts), f"时长越大候选应越多，实际 {counts}"
    assert counts[0] > 0


def test_candidates_exclude_origin_city():
    r = repo()
    city = r.resolve_city("深圳")
    origin_codes = {s.code for s in city.stations}
    picked = r.candidates(city, 120, 210, 1.3, 5000)
    assert not any(s.code in origin_codes for s, _ in picked)


def test_resolve_city_accepts_station_name():
    r = repo()
    assert r.resolve_city("深圳北").short == "深圳"
    assert r.resolve_city("阳朔").short == "桂林"


def test_county_assignment_quality():
    r = repo()
    cases = {
        "昆山南": "昆山市",
        "阳朔": "阳朔县",
        "绩溪北": "绩溪县",
        "义乌": "义乌市",
        "桐庐": "桐庐县",
    }
    for station, county in cases.items():
        hit = next((s for s in r._stations if s.name == station), None)
        assert hit is not None, f"数据集缺少 {station}"
        assert hit.county == county, f"{station} 应归属 {county}，实际 {hit.county}"
