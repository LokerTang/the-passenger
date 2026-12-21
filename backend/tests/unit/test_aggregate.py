"""聚合层的自洽性：省 → 市 → 区县 三层数字必须能对上。

聚合不联网、也不报错，错就是"数字悄悄不对"，界面照常显示、用户不会发现。
这组测试不依赖真实快照，用手工构造的车次把口径钉住：

  1. 点数 = 站数 = 三层树里站的总数；
  2. 市级/区县级的时长、票价都是其成员的最小值；
  3. 展示用的车次有上限，但**最便宜的那趟必须在里面**，卡片价格才对得上；
  4. 时长档位严格单调：3 小时能到的站，4/5 小时必须还在。
"""

from __future__ import annotations

from pathlib import Path

from app.crawler.parser import Train
from app.services import reach_service as rs

from helpers import make_service

DATE = "2026-12-10"


def _train(code: str, frm: str, to: str, dep: str, minutes: int, price: float | None = None) -> Train:
    seats = {"二等座": {"price": price, "discount": None}} if price else {}
    return Train(
        code=code,
        train_no=f"{code}-01",
        from_code=frm,
        to_code=to,
        dep=dep,
        arr="",
        minutes=minutes,
        seats=seats,
    )


def _found(service, spec: dict[str, int]):
    """按 {站编码: 最短分钟} 造一批 found，每站一趟车。"""
    out = {}
    for i, (code, minutes) in enumerate(spec.items()):
        station = service.repo.get(code)
        assert station is not None
        out[code] = {
            "station": station,
            "distance": 100.0,
            "trains": [_train(f"G{1000 + i}", "KQW", code, "08:00", minutes, 30.0)],
        }
    return out


def test_counts_and_tree_are_consistent(tmp_path: Path):
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    origin = repo.get("KQW")
    assert origin is not None

    found = _found(service, {"ASE": 50, "UMW": 150, "QBM": 200})
    stats = {"queried": 3, "cache_hits": 0, "stale_hits": 0, "offline_miss": 0, "errors": 0, "empty": 0, "foreign": 0}
    result = service._aggregate(city, 300, DATE, ["G"], found, stats, [origin])

    points = result["points"]
    groups = result["groups"]
    assert result["stats"]["station_count"] == len(points) == 3

    # 三层结构：每个站恰好出现一次
    codes_in_tree = [s["code"] for g in groups for c in g["cities"] for co in c["counties"] for s in co["stations"]]
    assert sorted(codes_in_tree) == sorted(found), "树里的站集合必须与输入一致，不能重复也不能丢"

    for g in groups:
        for c in g["cities"]:
            assert c["station_count"] == sum(len(co["stations"]) for co in c["counties"])
            assert c["minutes"] == min(co["minutes"] for co in c["counties"])
            for co in c["counties"]:
                assert co["minutes"] == min(s["minutes"] for s in co["stations"])
                priced = [s["price"] for s in co["stations"] if s["price"]]
                assert co["price"] == (min(priced) if priced else None)

    # 每个点都能在树里按 (省, 市, 区县) 找到
    keys = {(g["province"], c["city"], co["county"]) for g in groups for c in g["cities"] for co in c["counties"]}
    for p in points:
        assert (p["province"], p["city"], p["place"]) in keys, f"{p['name']} 在分组树里找不到"

    assert [p["minutes"] for p in points] == sorted(p["minutes"] for p in points), "点应按时长升序"
    assert all(p["minutes"] > 0 for p in points)
    cache.close()


def test_cheapest_train_is_always_listed(tmp_path: Path):
    """展示只列最快的几趟，但最便宜的那趟必须补进去，否则卡片价格无处可查。"""
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    origin = repo.get("KQW")
    assert origin is not None

    trains = [
        _train(f"G{9000 + i}", "KQW", "ASE", f"{6 + i:02d}:00", 40 + i * 5, 40.0 - i)
        for i in range(7)
    ]
    trains.append(_train("D7777", "KQW", "ASE", "20:00", 100, 5.0))  # 最慢但最便宜

    found = {"ASE": {"station": service.repo.get("ASE"), "distance": 90.0, "trains": trains}}
    stats = {"queried": 1, "cache_hits": 0, "stale_hits": 0, "offline_miss": 0, "errors": 0, "empty": 0, "foreign": 0}
    result = service._aggregate(city, 300, DATE, ["G"], found, stats, [origin])

    entry = result["groups"][0]["cities"][0]["counties"][0]["stations"][0]
    assert len(entry["trains"]) <= rs.MAX_TRAINS_PER_STATION
    assert any(t["code"] == "D7777" for t in entry["trains"]), "最便宜的车次必须出现在明细里"
    assert entry["price"] == 5.0, "卡片价格要覆盖全部车次，不能只算最快的那几趟"
    assert entry["train_count"] == len(trains), "train_count 是全部车次数，不是展示条数"
    cache.close()


def test_longer_budget_never_loses_stations(tmp_path: Path):
    """3 小时能到的站，4/5 小时必须还在 —— 逐档单调是用户最直观的正确性。"""
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    origin = repo.get("KQW")
    assert origin is not None

    spec = {"ASE": 50, "UMW": 150, "QBM": 200, "ASW": 250}
    found = _found(service, spec)

    seen: list[set[str]] = []
    for max_minutes in (180, 240, 300):
        narrowed = {
            code: {**item, "trains": [t for t in item["trains"] if t.minutes <= max_minutes]}
            for code, item in found.items()
        }
        narrowed = {k: v for k, v in narrowed.items() if v["trains"]}
        stats = {"queried": len(narrowed), "cache_hits": 0, "stale_hits": 0, "offline_miss": 0,
                 "errors": 0, "empty": 0, "foreign": 0}
        result = service._aggregate(city, max_minutes, DATE, ["G"], narrowed, stats, [origin])
        seen.append({p["name"] for p in result["points"]})

    assert seen[0] <= seen[1] <= seen[2], f"档位出现丢站：{seen}"
    assert len(seen[0]) == 2 and len(seen[1]) == 3 and len(seen[2]) == 4
    cache.close()


def test_departures_are_counted_from_real_trains(tmp_path: Path):
    """实际出发站按车次真实来源统计，不能只写"1 个站"。"""
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    origin = repo.get("KQW")
    assert origin is not None

    found = {
        "ASE": {
            "station": repo.get("ASE"),
            "distance": 90.0,
            "trains": [
                _train("G1", "KQW", "ASE", "08:00", 40, 30.0),
                _train("G2", "KQW", "ASE", "09:00", 42, 30.0),
                _train("G3", "GIW", "ASE", "10:00", 45, 30.0),  # 同城的贵阳站
            ],
        }
    }
    stats = {"queried": 1, "cache_hits": 0, "stale_hits": 0, "offline_miss": 0, "errors": 0, "empty": 0, "foreign": 0}
    result = service._aggregate(city, 180, DATE, ["G"], found, stats, [origin])

    dep = {d["name"]: d["trains"] for d in result["query"]["departures"]}
    assert dep.get("贵阳北") == 2 and dep.get("贵阳") == 1
    assert sum(dep.values()) <= 3
    cache.close()


def test_discount_marker_never_becomes_fake_rate(tmp_path: Path):
    """yp_ex 只给「是否浮动票价」标记（解析器存 1.0 占位）；列表接口没有原价，
    聚合层不能把它当成折扣率算出「10 折」之类假数字 —— discount 必须为 None。"""
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    origin = repo.get("KQW")
    assert origin is not None
    station = repo.get("ASE")
    assert station is not None
    train = Train(
        code="G1", train_no="G1-01", from_code="KQW", to_code="ASE",
        dep="08:00", arr="09:00", minutes=60,
        seats={"二等座": {"price": 74.5, "discount": 1.0}},
    )
    found = {"ASE": {"station": station, "distance": 100.0, "trains": [train]}}
    stats = {"queried": 1, "cache_hits": 0, "stale_hits": 0, "offline_miss": 0, "errors": 0, "empty": 0, "foreign": 0}
    result = service._aggregate(city, 300, DATE, ["G"], found, stats, [origin])
    stations = [s for g in result["groups"] for c in g["cities"] for co in c["counties"] for s in co["stations"]]
    assert len(stations) == 1
    assert stations[0]["discount"] is None, "未复核的浮动标记不能伪装成折扣率"
    assert stations[0]["price"] == 74.5
    cache.close()
