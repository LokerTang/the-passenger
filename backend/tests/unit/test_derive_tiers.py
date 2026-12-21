"""档位派生（v16）：只扫最高档，其余档位从同一批原始车次派生。

核心承诺（错一条都是「数字悄悄不对」）：
  1. 请求 1 小时也扫 5 小时档 —— 一次抓取把 1–5 小时五档都算好；
  2. 五档分别写入 reach_cache（分档位存，不省存储），之后换档查询直接命中、不再抓；
  3. 派生结果与逐档口径一致：每档只保留 0 < 分钟 <= 档位的车次，价格/车次数按该档
     子集重算，而不是沿用 5 小时档的数字；
  4. 档位严格单调：短档能到的站，长档必须还在；
  5. 进度 partial 只按「本次请求的档位」回传，查 1 小时不把 5 小时的站先画出来。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.crawler.parser import Train
from app.services import reach_service as rs

from helpers import make_service, noop_emit

# 贵阳半径（avg_speed=210, factor=1.3, *1.15）：1h≈313 / 2h≈626 / 3h≈940 / 4h≈1253 / 5h≈1566 km
# 车站实测距贵阳中心：安顺西 94 / 昆明 436 / 广州南 773 / 确山 989 / 上海虹桥 1510
DEST_MAP = {
    "ASE": "安顺西",
    "KMM": "昆明",
    "IZQ": "广州南",
    "QSN": "确山",
    "AOH": "上海虹桥",
}


def _train(code: str, to_code: str, minutes: int, price: float) -> Train:
    return Train(
        code=code,
        train_no=f"{code}-01",
        from_code="KQW",
        to_code=to_code,
        dep="08:00",
        arr="",
        minutes=minutes,
        seats={"二等座": {"price": price, "discount": None}},
    )


TRAINS: dict[str, list[Train]] = {
    # 同一站三趟车跨档：50 分钟/100 元、70 分钟/40 元、280 分钟/5 元（只在 5h 档出现）
    "ASE": [
        _train("G1", "ASE", 50, 100.0),
        _train("D2", "ASE", 70, 40.0),
        _train("G3", "ASE", 280, 5.0),
    ],
    "KMM": [_train("G4", "KMM", 100, 80.0)],
    "IZQ": [_train("G5", "IZQ", 150, 120.0)],
    "QSN": [_train("G6", "QSN", 200, 150.0)],
    "AOH": [_train("G7", "AOH", 250, 200.0)],
}

EXPECTED = {
    60: {"安顺西"},
    120: {"安顺西", "昆明"},
    180: {"安顺西", "昆明", "广州南"},
    240: {"安顺西", "昆明", "广州南", "确山"},
    300: {"安顺西", "昆明", "广州南", "确山", "上海虹桥"},
}


@pytest.fixture()
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    origin = repo.get("KQW")
    assert origin is not None
    pairs = []
    for code in DEST_MAP:
        dest = repo.get(code)
        assert dest is not None, code
        pairs.append((origin, dest, 1.0))

    calls = {"pairs_minutes": [], "get_od": 0, "pick": 0}

    async def fake_pick(_city, _date):
        calls["pick"] += 1
        return [origin]

    def fake_build_pairs(_city, _origins, max_minutes):
        calls["pairs_minutes"].append(max_minutes)
        return pairs

    async def fake_get_od(from_code: str, to_code: str, _date: str):
        calls["get_od"] += 1
        return {"trains": TRAINS.get(to_code, [])}, None, False

    monkeypatch.setattr(service, "_pick_origin_stations", fake_pick)
    monkeypatch.setattr(service, "_build_pairs", fake_build_pairs)
    monkeypatch.setattr(service, "_get_od", fake_get_od)
    monkeypatch.setattr(rs, "parse_result", lambda raw: raw["trains"])
    return repo, cache, service, city, calls


def test_one_scan_fills_all_five_tiers(rig):
    _repo, cache, service, city, calls = rig
    date = service.normalize_date(None)

    # 请求 1 小时档，也必须按 5 小时档扫描线路
    result = asyncio.run(service.search("贵阳", 60, None, ["G", "D", "C"], True, noop_emit))

    assert calls["pairs_minutes"] == [300], "抓取应固定扫 5 小时档，而不是按请求的 1 小时档"
    assert len(TRAINS) == calls["get_od"] == 5, "五条线路各查一次"

    assert result["stats"]["derived"] is True
    assert result["stats"]["scan_minutes"] == 300
    assert {p["name"] for p in result["points"]} == EXPECTED[60]
    assert result["query"]["max_minutes"] == 60

    # v18：五档分别落缓存，键是 v18|城市|入口站|分钟|日期|车种
    origin_code = cache.get_origin_hint(city.name)
    assert origin_code == "KQW", f"应记下本次入口站，实际 {origin_code!r}"
    stored_sets: list[set[str]] = []
    for tier in (60, 120, 180, 240, 300):
        key = f"v18|{city.name}|{origin_code}|{tier}|{date}|GDC"
        stored = cache.get_reach(key, 3600)
        assert stored is not None, f"{tier} 档没写进 reach_cache"
        names = {p["name"] for p in stored["points"]}
        assert names == EXPECTED[tier], f"{tier} 档站点不对"
        stored_sets.append(names)
    assert all(a < b for a, b in zip(stored_sets, stored_sets[1:])), "缓存里的各档也应单调递进"
    cache.close()


def test_derived_price_and_count_are_recomputed_per_tier(rig):
    """价格与车次数必须按该档子集重算：5h 才出现 280 分钟/5 元的车。"""
    _repo, cache, service, _city, _calls = rig

    tiers = {}
    for minutes in (60, 120, 300):
        res = asyncio.run(service.search("贵阳", minutes, None, ["G", "D", "C"], True, noop_emit))
        station = next(
            s
            for g in res["groups"]
            for c in g["cities"]
            for co in c["counties"]
            for s in co["stations"]
            if s["station"] == "安顺西"
        )
        tiers[minutes] = (station["train_count"], station["price"], len(station["trains"]))

    assert tiers[60] == (1, 100.0, 1), f"1h 档只该有 50 分钟那趟：{tiers[60]}"
    assert tiers[120] == (2, 40.0, 2), f"2h 档加 70 分钟那趟，最低价 40：{tiers[120]}"
    assert tiers[300] == (3, 5.0, 3), f"5h 档才含 280 分钟/5 元那趟：{tiers[300]}"
    cache.close()


def test_tiers_are_monotonic(rig):
    _repo, cache, service, _city, _calls = rig
    seen: list[set[str]] = []
    for minutes in (60, 120, 180, 240, 300):
        res = asyncio.run(service.search("贵阳", minutes, None, ["G", "D", "C"], True, noop_emit))
        seen.append({p["name"] for p in res["points"]})
    assert seen == [EXPECTED[m] for m in (60, 120, 180, 240, 300)]
    assert all(a < b for a, b in zip(seen, seen[1:])), f"档位不单调：{seen}"
    cache.close()


def test_switching_tier_hits_cache_without_fetching(rig):
    """一次抓取后，同城换档查询必须直接命中缓存（桌面端实时查询的加速来源）。"""
    _repo, cache, service, _city, calls = rig
    asyncio.run(service.search("贵阳", 60, None, ["G", "D", "C"], True, noop_emit))
    assert calls["get_od"] == 5

    calls["get_od"] = 0
    calls["pick"] = 0
    for minutes in (120, 180, 240, 300, 60):
        res = asyncio.run(service.search("贵阳", minutes, None, ["G", "D", "C"], False, noop_emit))
        assert res["stats"]["cached"] is True, f"{minutes} 档没命中缓存"
        assert {p["name"] for p in res["points"]} == EXPECTED[minutes]

    assert calls["get_od"] == 0, "命中缓存不应再发任何 OD 请求"
    assert calls["pick"] == 0, "命中缓存连选站都不应重跑"
    cache.close()


def test_partial_progress_respects_requested_tier(rig):
    """查 1 小时档时，进度事件里的 partial 点不能先把 3/5 小时的站画出来。"""
    _repo, _cache, service, _city, _calls = rig
    events: list[dict] = []

    async def emit(evt: dict) -> None:
        events.append(evt)

    asyncio.run(service.search("贵阳", 60, None, ["G", "D", "C"], True, emit))
    partials = [e for e in events if e["phase"] == "querying" and "points" in e]
    assert partials, "应有进度事件"
    last = partials[-1]
    assert last["points"], "最后一条进度应已有发现的站"
    assert {p["name"] for p in last["points"]} == EXPECTED[60]
    assert last["found"] == len(last["points"])
