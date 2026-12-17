"""车站仓储测试：验证"时长 → 候选站"的单调性与归属解析。"""

from __future__ import annotations

from pathlib import Path

from app.repos.station_repo import StationRepo

DATA = Path(__file__).resolve().parents[2] / "data"


def repo() -> StationRepo:
    return StationRepo(DATA)


def test_dataset_loads():
    """数据集结构自洽即可，不写死站点数/城市数（随数据增长会假失败）。"""
    r = repo()
    assert r.size == len(r._stations) > 0
    cities = r.all_cities()
    assert cities, "至少应解析出城市"
    assert all(c.stations for c in cities), "每个城市至少应有一个站"
    for s in r._stations:
        assert s.code and s.name and s.city
        assert -180 <= s.lng <= 180 and -90 <= s.lat <= 90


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


def test_station_coords_stay_near_own_region():
    """站址必须落在自己区县/城市附近，防止同名站串位。

    station_geo.json 是按**站名**匹配的，全国重名站极多（东升、先锋、兴安、绥阳…），
    查回来的坐标可能落在几千里外同名的那一个。曾经有 200 个站因此跑到了别的省份，
    把距离粗筛彻底带偏 —— 昆明 3 小时圈里冒出哈尔滨、徐州、兰州。
    这条测试盯的是数据本身，生成脚本再出问题会当场红。
    """
    import json

    from app.repos.station_repo import haversine_km

    data = json.loads((DATA / "regions.json").read_text(encoding="utf-8"))
    city_center = {c["adcode"]: c["center"] for p in data for c in p["cities"]}
    county_center = {}
    for prov in data:
        for c in prov["cities"]:
            for k in c.get("counties") or []:
                county_center[(c["adcode"], k["name"])] = k.get("center")

    bad: list[str] = []
    for s in repo()._stations:
        kc = county_center.get((s.city_adcode, s.county)) if s.county else None
        cc = city_center.get(s.city_adcode)
        if kc:
            anchor, limit = kc, 120.0
        elif cc:
            anchor, limit = cc, 300.0
        else:
            continue
        d = haversine_km(s.lng, s.lat, anchor[0], anchor[1])
        if d > limit:
            bad.append(f"{s.name}({s.city}) 偏 {d:.0f}km")

    assert not bad, f"{len(bad)} 个站坐标离所属区县过远，疑似同名站串位：{bad[:8]}"
