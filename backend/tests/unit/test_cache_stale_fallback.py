"""交互查询的旧缓存兜底（stale_fallback_days）。

新装桌面带一份快照，但快照里每对线路只保留最新一天；部分线路的最新日期已经
超过 7 天复用窗口。查询「明天」时这些线路会整城联网重抓（实测深圳 46 对、
2~4 分钟），「元旦」等远期日期更是 200+ 对全冷抓，极易被 12306 封 IP。
兜底：7 天窗口找不到时，45 天内查过的同一对线路先复用并标记参考日期。
构建/导出脚本显式设为 0，保持「旧缓存算未命中 → 重抓刷新」。
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from helpers import make_service


def _fake_fetch(service, calls: list[tuple[str, str, str]], result=None):
    async def fake(from_code: str, to_code: str, travel_date: str):
        calls.append((from_code, to_code, travel_date))
        return ["fresh"] if result is None else result

    service.client.fetch_od = fake  # type: ignore[assignment]


def test_old_pair_reused_with_reference_date_without_live_fetch(tmp_path: Path):
    _repo, cache, service = make_service(
        tmp_path, offline=False, cache_reuse_days=7, stale_fallback_days=45
    )
    cache.put_od("KQW", "ASE", "2026-12-05", ["old-train"])
    calls: list[tuple[str, str, str]] = []
    _fake_fetch(service, calls)

    raw, source_date, from_cache = asyncio.run(service._get_od("KQW", "ASE", "2026-12-23"))
    assert raw == ["old-train"] and from_cache is True
    assert source_date == "2026-12-05", "必须把真实参考日期带回去，界面会标注"
    assert calls == [], "45 天内的旧数据不应触发联网"
    cache.close()


def test_fallback_zero_keeps_strict_refetch(tmp_path: Path):
    """构建/导出脚本用 0：旧缓存仍算未命中，保证能抓到新日期。"""
    _repo, cache, service = make_service(
        tmp_path, offline=False, cache_reuse_days=7, stale_fallback_days=0
    )
    cache.put_od("KQW", "ASE", "2026-12-05", ["old-train"])
    calls: list[tuple[str, str, str]] = []
    _fake_fetch(service, calls)
    raw, source_date, from_cache = asyncio.run(service._get_od("KQW", "ASE", "2026-12-23"))
    assert raw == ["fresh"] and source_date is None and from_cache is False
    assert calls == [("KQW", "ASE", "2026-12-23")]
    cache.close()


def test_fallback_respects_max_age(tmp_path: Path):
    _repo, cache, service = make_service(
        tmp_path, offline=False, cache_reuse_days=7, stale_fallback_days=45
    )
    # 12-05 距 2027-02-01 已 58 天，超出 45 天上限，不能无限期复用
    cache.put_od("KQW", "ASE", "2026-12-05", ["too-old"])
    calls: list[tuple[str, str, str]] = []
    _fake_fetch(service, calls)
    raw, source_date, from_cache = asyncio.run(service._get_od("KQW", "ASE", "2027-02-01"))
    assert raw == ["fresh"] and from_cache is False
    assert calls == [("KQW", "ASE", "2027-02-01")]
    cache.close()


def test_production_default_enables_fallback_but_scripts_disable_it():
    from app.core.config import Settings

    assert Settings.model_fields["stale_fallback_days"].default == 45
    root = Path(__file__).resolve().parents[3]
    build = (root / "backend" / "scripts" / "build_snapshot.py").read_text(encoding="utf-8")
    export = (root / "backend" / "scripts" / "export_static.py").read_text(encoding="utf-8")
    assert "stale_fallback_days=0" in build and "stale_fallback_days=0" in export


def test_empty_stale_reply_does_not_pin_reference_date(tmp_path: Path):
    """空响应借用的旧日期不能拉低整城 reference_date（否则 SLA 永远卡在旧日期）。"""
    from helpers import noop_emit, station_pairs

    repo, cache, service = make_service(
        tmp_path,
        offline=False,
        cache_reuse_days=3,
        stale_fallback_days=0,
    )
    # 12-24 查不到，但 12-21 存了一条空响应（3 天内可复用），借的是旧日期
    cache.put_od("KQW", "ASE", "2026-12-21", [])
    calls: list[tuple[str, str, str]] = []
    _fake_fetch(service, calls)
    city = repo.resolve_city("厦门")
    pairs = station_pairs(service, "KQW", "ASE")
    _found, stats = asyncio.run(
        service._fetch_all(
            city, pairs, "2026-12-24", ["G", "D", "C"], 300, len(pairs), noop_emit
        )
    )
    assert stats["cache_hits"] >= 1
    assert not stats.get("reference_date"), "空响应的旧日期不该成为整城参考日期"
    cache.close()
