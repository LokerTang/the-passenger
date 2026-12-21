"""抓取阶段的防御：什么算"可达"，什么必须丢掉。

12306 的响应是"城市对"级别的，里面混着各种不该计入的东西。这里每一条防线
失守都会让「可达」变成假话 —— 而且不会报错，只是地图上多一个或少的点。

守五条：
  1. 车次的实际出发站必须属于查询城市（防止城市扩展规则变了之后混进异地车次）；
  2. 超出半径的到达站不收（响应按城市扩展，可能远超粗筛范围）；
  3. 站库里没有的到达站直接跳过，不能崩；
  4. 车种与时长必须真的过滤（X/G/T/K/D/C + 0 < 分钟 <= 阈值）；
  5. 被限流/预算耗尽时立刻收工，且不写任何「无高铁」结论。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.errors import BudgetExhausted, UpstreamBlocked
from app.crawler.parser import DEFAULT_TRAIN_TYPES, Train
from app.services import reach_service as rs

from helpers import make_service, noop_emit, station_pairs


def _train(code: str, frm: str, to: str, minutes: int) -> Train:
    return Train(code=code, train_no=f"{code}-01", from_code=frm, to_code=to, dep="08:00",
                 arr="", minutes=minutes, seats={"二等座": {"price": 30.0, "discount": None}})


def _run(service, city, pairs, trains, monkeypatch, max_minutes: int = 180, types=DEFAULT_TRAIN_TYPES):
    async def fake_get_od(from_code: str, to_code: str, travel_date: str):
        return ({"trains": trains}, None, False)

    monkeypatch.setattr(service, "_get_od", fake_get_od)
    monkeypatch.setattr(rs, "parse_result", lambda raw: raw["trains"])
    return asyncio.run(
        service._fetch_all(city, pairs, "2026-12-10", list(types), max_minutes, len(pairs), noop_emit)
    )


def test_foreign_train_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """车次的出发站不属于本城 —— 不能算成"从这里能到"。"""
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    pairs = station_pairs(service, "KQW", "ASE")

    trains = [
        _train("G1", "KQW", "ASE", 60),  # 正常
        _train("G2", "NKH", "ASE", 50),  # 南京南出发，不该算
    ]
    found, stats = _run(service, city, pairs, trains, monkeypatch)

    assert stats["foreign"] == 1, "异地车次应被计入 foreign"
    assert set(found) == {"ASE"}
    assert len(found["ASE"]["trains"]) == 1
    cache.close()


def test_destination_beyond_radius_is_dropped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """响应按城市扩展，可能带回远超粗筛半径的站 —— 按距离再兜一次。"""
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    pairs = station_pairs(service, "KQW", "ASE")

    real = rs.haversine_km
    monkeypatch.setattr(rs, "haversine_km", lambda *a: 5000.0 if a[2:] else real(*a))
    trains = [_train("G1", "KQW", "ASE", 60)]

    found, _stats = _run(service, city, pairs, trains, monkeypatch)

    assert found == {}, "超出半径的到达站必须丢掉"
    cache.close()


def test_unknown_destination_code_does_not_crash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    pairs = station_pairs(service, "KQW", "ASE")

    trains = [_train("G1", "KQW", "ZZZZ", 60), _train("G2", "KQW", "ASE", 60)]
    found, _stats = _run(service, city, pairs, trains, monkeypatch)

    assert set(found) == {"ASE"}, "站库里没有的编码应被跳过，不影响其它车次"
    cache.close()


def test_type_and_duration_filter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    pairs = station_pairs(service, "KQW", "ASE")

    trains = [
        _train("G1", "KQW", "ASE", 60),
        _train("T1", "KQW", "ASE", 58),  # 2026 版 T = 300 km/h 高速，应保留
        _train("K1", "KQW", "ASE", 55),  # 2026 版 K = 200–250 km/h，应保留
        _train("V1", "KQW", "ASE", 55),  # 普速 V，不在高速字头
        _train("S1", "KQW", "ASE", 55),  # 市郊 S，明确不纳入
        _train("D1", "KQW", "ASE", 200),  # 超过 180 分钟
        _train("C1", "KQW", "ASE", 0),  # 时刻缺失，分钟为 0
    ]
    found, _stats = _run(service, city, pairs, trains, monkeypatch)

    kept = [t.code for t in found["ASE"]["trains"]]
    assert kept == ["G1", "T1", "K1"], f"只应保留高速字头且时长合法的车次，实际 {kept}"
    cache.close()


def test_blocked_stops_early_and_teaches_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """限流即收工：不继续烧请求，也不能据此写下「无高铁」。"""
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    pairs = station_pairs(service, "KQW", "ASE", "UMW", "GLE")

    async def fake_get_od(from_code: str, to_code: str, travel_date: str):
        raise UpstreamBlocked("blocked")

    monkeypatch.setattr(service, "_get_od", fake_get_od)
    found, stats = asyncio.run(
        service._fetch_all(city, pairs, "2026-12-10", ["G", "D", "C"], 180, len(pairs), noop_emit)
    )

    assert stats["blocked"] is True
    assert stats["queried"] == 0, "被拦截的那条不计入已查"
    assert found == {}
    assert cache.known_non_hsr() == set(), "限流不能得出任何负标记"
    cache.close()


def test_budget_exhausted_is_flagged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    pairs = station_pairs(service, "KQW", "ASE")

    async def fake_get_od(from_code: str, to_code: str, travel_date: str):
        raise BudgetExhausted("budget")

    monkeypatch.setattr(service, "_get_od", fake_get_od)
    _found, stats = asyncio.run(
        service._fetch_all(city, pairs, "2026-12-10", ["G", "D", "C"], 180, len(pairs), noop_emit)
    )

    assert stats["budget_exhausted"] is True
    assert cache.known_non_hsr() == set(), "预算耗尽同样不能得出负标记"
    cache.close()


def test_offline_miss_is_counted_not_fatal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """离线未命中只是"这条线路没数据"，要计数并继续，不能让整次查询失败。"""
    repo, cache, service = make_service(tmp_path, offline=True)
    city = repo.resolve_city("贵阳")
    pairs = station_pairs(service, "KQW", "ASE", "UMW")

    _found, stats = asyncio.run(
        service._fetch_all(city, pairs, "2026-12-10", ["G", "D", "C"], 180, len(pairs), noop_emit)
    )

    assert stats["offline_miss"] == len(pairs)
    assert stats["queried"] == len(pairs)
    cache.close()
