"""2026 版《列车车次编排规定》车种口径（第二批 2026-12-28 生效）。

T/K 不再是普速：T=300 km/h、K=200–250 km/h 动车组；X 预留给 >350 km/h；
D=动集、C=城际；S 市郊明确不纳入（以后也不加）；普速 Z/N/V/Y 继续排除。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from app.api.routes.reach import ReachRequest
from app.crawler.parser import (
    DEFAULT_TRAIN_TYPES,
    HSR_PREFIX,
    Train,
    parse_result,
)
from app.services import reach_service as rs

from helpers import load_sample, make_service, noop_emit


def _train(code: str, minutes: int = 60) -> Train:
    return Train(
        code=code,
        train_no=code + "-01",
        from_code="KQW",
        to_code="ASE",
        dep="08:00",
        arr="09:00",
        minutes=minutes,
    )


def test_prefix_matches_2026_numbering_and_excludes_s():
    assert HSR_PREFIX == ("X", "G", "T", "K", "D", "C")
    assert DEFAULT_TRAIN_TYPES == ["X", "G", "T", "K", "D", "C"]
    assert list(rs.TRAIN_ORDER) == list(HSR_PREFIX), "缓存键顺序按速度从高到低"
    for letter in ("S", "Z", "N", "V", "Y", "B"):
        assert letter not in HSR_PREFIX


def test_is_hsr_recognizes_new_high_speed_letters():
    for code in ("X1", "G1102", "T131", "K123", "D1", "C1"):
        assert _train(code).is_hsr, f"{code} 应算高速/动车组"
    for code in ("S1", "V123", "Z3", "N3", "Y1"):
        assert not _train(code).is_hsr, f"{code} 不应算高速"


def test_parser_accepts_new_code_from_fixture():
    sample = load_sample()
    rows = sample["result"]
    first = rows[0].split("|")
    assert first[3] == "G1102"
    first[3] = "T131"
    t = parse_result(["|".join(first)])[0]
    assert t.code == "T131" and t.is_hsr, "12-28 后 12306 返回的 T 字头必须被识别"
    first[3] = "K123"
    assert parse_result(["|".join(first)])[0].is_hsr
    first[3] = "S1"
    assert not parse_result(["|".join(first)])[0].is_hsr, "S 市郊不纳入"


def test_filter_with_default_types_keeps_t_k_x_and_drops_s_slow(tmp_path: Path):
    _repo, cache, service = make_service(tmp_path, offline=True)
    trains = [
        _train(c) for c in ("X1", "G1", "T131", "K123", "D1", "C1", "S1", "V123", "Z3", "N3", "Y1")
    ]
    kept = service._filter(trains, list(DEFAULT_TRAIN_TYPES), 300)
    assert [t.code for t in kept] == ["X1", "G1", "T131", "K123", "D1", "C1"]
    cache.close()


def test_api_default_request_uses_new_types():
    req = ReachRequest(origin="深圳")
    assert req.train_types == DEFAULT_TRAIN_TYPES


def test_default_search_cache_key_uses_v18_and_full_suffix(tmp_path: Path):
    """不传车种时走默认口径 X/G/T/K/D/C，键带 v18 与 XGTKDC 后缀。"""
    _repo, cache, service = make_service(tmp_path)
    captured: list[str] = []

    class _Stop(Exception):
        pass

    original = cache.get_reach

    def fake_get_reach(key: str, ttl: int):
        captured.append(key)
        raise _Stop

    cache.get_reach = fake_get_reach  # type: ignore[assignment]
    try:
        try:
            asyncio.run(service.search("深圳", 120, None, None, False, noop_emit))
        except _Stop:
            pass
    finally:
        cache.get_reach = original  # type: ignore[assignment]

    assert captured and captured[0].startswith("v18|"), captured
    assert captured[0].endswith("|XGTKDC"), captured[0]

    # 显式传全量车种（顺序打乱）应得到同一个键（无 X 时后缀 GTKDC）
    captured.clear()
    cache.get_reach = fake_get_reach  # type: ignore[assignment]
    try:
        try:
            asyncio.run(
                service.search("深圳", 120, None, ["C", "G", "K", "T", "D"], False, noop_emit)
            )
        except _Stop:
            pass
    finally:
        cache.get_reach = original  # type: ignore[assignment]
    assert captured and captured[0].endswith("|GTKDC"), captured
    cache.close()
