"""「无高铁」负标记的证据要求。

踩过的坑：某条 OD 没有直达车（响应为空）被当成「这座城市没有高铁」，
安顺西因此被标黑，代表站退化到从未抓过的关岭 —— 贵阳 4h 比 3h 少 10 站，
整座安顺在离线包里静默消失。

规则：只有「联网取回、且确实有车次」的响应，才允许得出负标记。
离线回放缓存、空响应一律不学习。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import reach_service as rs

from test_probe_cache_version import _service


def _pair(service, origin_code: str, dest_code: str):
    origin = service.repo.get(origin_code)
    dest = service.repo.get(dest_code)
    assert origin is not None and dest is not None
    return [(origin, dest, 10.0)]


def _run_fetch(service, city, pairs, raw, from_cache, monkeypatch):
    async def fake_get_od(from_code, to_code, travel_date):
        return raw, None, from_cache

    async def noop(_event: dict) -> None:
        return None

    monkeypatch.setattr(service, "_get_od", fake_get_od)
    return asyncio.run(service._fetch_all(city, pairs, "2026-12-10", ["G", "D", "C"], 180, len(pairs), noop))


def test_empty_response_does_not_mark_non_hsr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo, cache, service = _service(tmp_path)
    city = repo.resolve_city("贵阳")
    pairs = _pair(service, "KQW", "ASE")  # 贵阳北 -> 安顺西

    _run_fetch(service, city, pairs, raw=[], from_cache=False, monkeypatch=monkeypatch)

    assert "ASE" not in cache.known_non_hsr(), "空响应只是这条 OD 没有直达车，不能证明安顺西没有高铁"
    cache.close()


def test_replayed_cache_does_not_teach_non_hsr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """离线导出只读缓存，不能把缓存里的空/慢车当成新证据反复写标记。"""
    repo, cache, service = _service(tmp_path)
    city = repo.resolve_city("贵阳")
    pairs = _pair(service, "KQW", "ASE")

    slow = [SimpleNamespace(is_hsr=False, from_code="KQW", to_code="ASE", code="K123", minutes=200)]
    monkeypatch.setattr(rs, "parse_result", lambda _raw: slow)
    _run_fetch(service, city, pairs, raw=[{"x": 1}], from_cache=True, monkeypatch=monkeypatch)

    assert cache.known_non_hsr() == set(), "回放缓存不应产生新的负标记"
    cache.close()


def test_fresh_slow_only_response_marks_non_hsr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """正向对照：真联网查回一堆普速车、且全城无 G/D/C，才允许标记。"""
    repo, cache, service = _service(tmp_path)
    city = repo.resolve_city("贵阳")
    pairs = _pair(service, "KQW", "ASE")

    slow = [SimpleNamespace(is_hsr=False, from_code="KQW", to_code="ASE", code="K123", minutes=200)]
    monkeypatch.setattr(rs, "parse_result", lambda _raw: slow)
    _run_fetch(service, city, pairs, raw=[{"x": 1}], from_cache=False, monkeypatch=monkeypatch)

    assert "ASE" in cache.known_non_hsr(), "新鲜数据里整城都没有高铁，才应写下负标记"
    cache.close()
