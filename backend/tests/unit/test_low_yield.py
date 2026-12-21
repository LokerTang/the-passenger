"""低产方向剪枝：空响应复用的阶梯 TTL、抽样复验配额，避免新直达车被藏太久。"""
from __future__ import annotations

import asyncio
from pathlib import Path

from helpers import make_service


def _fake_fetch(service, calls: list[tuple[str, str]], result=None):
    async def fake_fetch(from_code: str, to_code: str, travel_date: str):
        calls.append((from_code, to_code))
        return ["fresh"] if result is None else result

    service.client.fetch_od = fake_fetch  # type: ignore[assignment]


def test_first_confirmation_reuses_only_short_window(tmp_path: Path):
    """只确认过一次的空响应按 first 档（4 天）复用，超过就重查，不再一藏 14 天。"""
    _repo, cache, service = make_service(
        tmp_path,
        cache_reuse_days=3,
        empty_reuse_days=14,
        empty_reuse_first_days=4,
        empty_reuse_second_days=7,
        offline=False,
    )
    cache.put_od("KQW", "ASE", "2026-12-10", [])
    calls: list[tuple[str, str]] = []
    _fake_fetch(service, calls)

    # 6 天差 > first 4 天：不当作可复用，重新联网
    raw, source_date, from_cache = asyncio.run(service._get_od("KQW", "ASE", "2026-12-16"))
    assert raw == ["fresh"] and source_date is None and from_cache is False
    assert calls == [("KQW", "ASE")]
    cache.close()


def test_empty_reuse_ttl_ladder_by_confirmations(tmp_path: Path):
    """一次→4 天、两次→7 天、三次→14 天（不超过 empty_reuse_days 上限）。"""
    _repo, cache, service = make_service(
        tmp_path,
        cache_reuse_days=3,
        empty_reuse_days=14,
        empty_reuse_first_days=4,
        empty_reuse_second_days=7,
        offline=False,
    )
    # 两次确认的日期（最近 12-10）
    cache.put_od("KQW", "ASE", "2026-12-09", [])
    cache.put_od("KQW", "ASE", "2026-12-10", [])

    async def boom(*_a, **_k):
        raise AssertionError("第二次确认在 7 天窗口内应直接复用")

    service.client.fetch_od = boom  # type: ignore[assignment]
    raw, source, from_cache = asyncio.run(service._get_od("KQW", "ASE", "2026-12-16"))
    assert raw == [] and source == "2026-12-10" and from_cache is True

    # 8 天差超过 second 7 天 → 必须重查
    calls: list[tuple[str, str]] = []
    _fake_fetch(service, calls)
    raw2, _src2, from_cache2 = asyncio.run(service._get_od("KQW", "ASE", "2026-12-18"))
    assert raw2 == ["fresh"] and from_cache2 is False
    cache.close()

    # 三次确认：10 天差仍在 14 天窗口内
    _repo, cache3, service3 = make_service(
        tmp_path,
        db_name="c3.db",
        cache_reuse_days=3,
        empty_reuse_days=14,
        empty_reuse_first_days=4,
        empty_reuse_second_days=7,
        offline=False,
    )
    for d in ("2026-12-08", "2026-12-09", "2026-12-10"):
        cache3.put_od("KQW", "ASE", d, [])
    service3.client.fetch_od = boom  # type: ignore[assignment]
    raw3, src3, from_cache3 = asyncio.run(service3._get_od("KQW", "ASE", "2026-12-20"))
    assert raw3 == [] and src3 == "2026-12-10" and from_cache3 is True
    cache3.close()


def test_empty_od_beyond_prune_window_is_refetched(tmp_path: Path):
    _repo, cache, service = make_service(
        tmp_path,
        cache_reuse_days=3,
        empty_reuse_days=14,
        empty_reuse_first_days=4,
        empty_reuse_second_days=7,
        offline=False,
    )
    for d in ("2026-10-28", "2026-10-30", "2026-11-01"):
        cache.put_od("KQW", "ASE", d, [])  # 49 天前，超过 14 天
    calls: list[tuple[str, str]] = []
    _fake_fetch(service, calls)
    raw, source_date, from_cache = asyncio.run(service._get_od("KQW", "ASE", "2026-12-20"))
    assert raw == ["fresh"] and source_date is None and from_cache is False
    assert calls == [("KQW", "ASE")]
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


def test_probe_targets_oldest_first_and_budget(tmp_path: Path):
    """复验配额：只挑超过 probe 天数未确认的旧空方向，最旧优先，受 limit 限制。"""
    _repo, cache, _service = make_service(tmp_path, offline=False)
    now = 2_000_000_000
    old = now - 10 * 86400
    mid = now - 8 * 86400
    recent = now - 2 * 86400
    cache.put_od("KQW", "ASE", "2026-12-18", [], fetched_at=old)
    cache.put_od("KQW", "TLU", "2026-12-18", [], fetched_at=mid)
    cache.put_od("KQW", "XYZ", "2026-12-18", [], fetched_at=recent)
    targets = {("KQW", "ASE"), ("KQW", "TLU"), ("KQW", "XYZ")}

    picked1 = cache.pick_empty_probe_targets(
        targets, "2026-12-20", max_days=14, min_age_seconds=7 * 86400, limit=1, now=now
    )
    assert picked1 == {("KQW", "ASE")}, "只挑最旧且超过 probe 天数的一条"

    picked2 = cache.pick_empty_probe_targets(
        targets, "2026-12-20", max_days=14, min_age_seconds=7 * 86400, limit=5, now=now
    )
    assert picked2 == {("KQW", "ASE"), ("KQW", "TLU")}, "最近刚确认过的不占复验配额"

    assert (
        cache.pick_empty_probe_targets(
            targets, "2026-12-20", max_days=14, min_age_seconds=7 * 86400, limit=0, now=now
        )
        == set()
    )
    cache.close()


def test_probe_empty_bypasses_reuse_and_refetches(tmp_path: Path):
    """被抽中的空方向即使仍在复用窗口内也要联网复验。"""
    _repo, cache, service = make_service(
        tmp_path,
        cache_reuse_days=3,
        empty_reuse_days=14,
        empty_reuse_first_days=4,
        empty_reuse_second_days=7,
        offline=False,
    )
    for d in ("2026-12-08", "2026-12-09", "2026-12-10"):
        cache.put_od("KQW", "ASE", d, [])
    # 不探测时会走阶梯复用（三次确认，10 天差 < 14 天）
    calls: list[tuple[str, str]] = []
    _fake_fetch(service, calls, result=["now-has-direct"])
    raw, _src, from_cache = asyncio.run(
        service._get_od("KQW", "ASE", "2026-12-20", probe_empty=True)
    )
    assert raw == ["now-has-direct"] and from_cache is False and calls == [("KQW", "ASE")]
    cache.close()
