"""低产方向剪枝：确认无直达（空响应）的 OD 延长复用窗，不每轮重发请求。"""
from __future__ import annotations

import asyncio
from pathlib import Path

from helpers import make_service


def test_empty_od_is_reused_past_normal_window(tmp_path: Path):
    _repo, cache, service = make_service(
        tmp_path, cache_reuse_days=3, empty_reuse_days=14, offline=False
    )
    # 10 天前的空响应：超过 3 天常规复用窗，但在 14 天低产剪枝窗内
    cache.put_od("KQW", "ASE", "2026-12-10", [])

    async def boom(*_a, **_k):
        raise AssertionError("已确认无直达的低产方向不应重复联网")

    service.client.fetch_od = boom  # type: ignore[assignment]
    raw, source_date, from_cache = asyncio.run(
        service._get_od("KQW", "ASE", "2026-12-20")
    )
    assert raw == [] and source_date == "2026-12-10" and from_cache is True
    cache.close()


def test_empty_od_beyond_prune_window_is_refetched(tmp_path: Path):
    _repo, cache, service = make_service(
        tmp_path, cache_reuse_days=3, empty_reuse_days=14, offline=False
    )
    cache.put_od("KQW", "ASE", "2026-11-01", [])  # 49 天前，超过 14 天
    called: list[tuple[str, str]] = []

    async def fake_fetch(from_code: str, to_code: str, travel_date: str):
        called.append((from_code, to_code))
        return ["new"]

    service.client.fetch_od = fake_fetch  # type: ignore[assignment]
    raw, source_date, from_cache = asyncio.run(
        service._get_od("KQW", "ASE", "2026-12-20")
    )
    assert raw == ["new"] and source_date is None and from_cache is False
    assert called == [("KQW", "ASE")]
    cache.close()


def test_non_empty_od_not_used_via_empty_prune(tmp_path: Path):
    """低产剪枝只认空响应：窗口里若有非空历史，不走这条兜底（该走正常复用或重抓）。"""
    _repo, cache, service = make_service(
        tmp_path, cache_reuse_days=3, empty_reuse_days=14, offline=False
    )
    cache.put_od("KQW", "ASE", "2026-12-10", ["has-train"])
    called: list[int] = []

    async def fake_fetch(from_code: str, to_code: str, travel_date: str):
        called.append(1)
        return ["fresh"]

    service.client.fetch_od = fake_fetch  # type: ignore[assignment]
    raw, _source, from_cache = asyncio.run(service._get_od("KQW", "ASE", "2026-12-20"))
    assert raw == ["fresh"] and from_cache is False and called == [1]
    cache.close()


def test_empty_reuse_disabled(tmp_path: Path):
    _repo, cache, service = make_service(
        tmp_path, cache_reuse_days=3, empty_reuse_days=0, offline=False
    )
    cache.put_od("KQW", "ASE", "2026-12-10", [])
    calls = 0

    async def fake_fetch(*_a):
        nonlocal calls
        calls += 1
        return ["fresh"]

    service.client.fetch_od = fake_fetch  # type: ignore[assignment]
    raw, _d, from_cache = asyncio.run(service._get_od("KQW", "ASE", "2026-12-20"))
    assert raw == ["fresh"] and from_cache is False and calls == 1
    cache.close()
