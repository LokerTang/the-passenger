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

from helpers import make_service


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
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    pairs = _pair(service, "KQW", "ASE")  # 贵阳北 -> 安顺西

    _run_fetch(service, city, pairs, raw=[], from_cache=False, monkeypatch=monkeypatch)

    assert "ASE" not in cache.known_non_hsr(), "空响应只是这条 OD 没有直达车，不能证明安顺西没有高铁"
    cache.close()


def test_replayed_cache_does_not_teach_non_hsr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """离线导出只读缓存，不能把缓存里的空/慢车当成新证据反复写标记。"""
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    pairs = _pair(service, "KQW", "ASE")

    slow = [SimpleNamespace(is_hsr=False, from_code="KQW", to_code="ASE", code="K123", minutes=200)]
    monkeypatch.setattr(rs, "parse_result", lambda _raw: slow)
    _run_fetch(service, city, pairs, raw=[{"x": 1}], from_cache=True, monkeypatch=monkeypatch)

    assert cache.known_non_hsr() == set(), "回放缓存不应产生新的负标记"
    cache.close()


def test_fresh_slow_only_response_marks_non_hsr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """正向对照：真联网查回一堆普速车、且全城无 G/D/C，才允许标记。"""
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    pairs = _pair(service, "KQW", "ASE")

    slow = [SimpleNamespace(is_hsr=False, from_code="KQW", to_code="ASE", code="K123", minutes=200)]
    monkeypatch.setattr(rs, "parse_result", lambda _raw: slow)
    _run_fetch(service, city, pairs, raw=[{"x": 1}], from_cache=False, monkeypatch=monkeypatch)

    assert "ASE" in cache.known_non_hsr(), "新鲜数据里整城都没有高铁，才应写下负标记"
    cache.close()


def test_city_with_one_hsr_station_marks_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """同城只要有一个站确认有高铁，就不能把同城另一个站标成「无高铁」。

    这条是 827 条误标里 42% 的来源：12306 按城市扩展，查 A 站返回的可能
    全是 B 站的车次，"A 没出现在结果里"只说明它不是实际到达站。
    """
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    pairs = _pair(service, "KQW", "ASE") + _pair(service, "KQW", "ASW")

    hsr_to_asw = [SimpleNamespace(is_hsr=True, from_code="KQW", to_code="ASW", code="G1", minutes=40)]

    async def fake_get_od(from_code, to_code, travel_date):
        # 查安顺西没有高铁车次，查安顺站有 —— 两站同属安顺
        return (hsr_to_asw if to_code == "ASW" else [{"x": 1}], None, False)

    def fake_parse(raw):
        if isinstance(raw, list) and raw and isinstance(raw[0], dict):
            return hsr_to_asw
        return [SimpleNamespace(is_hsr=False, from_code="KQW", to_code="ASE", code="K123", minutes=200)]

    monkeypatch.setattr(service, "_get_od", fake_get_od)
    monkeypatch.setattr(rs, "parse_result", fake_parse)

    async def noop(_event: dict) -> None:
        return None

    asyncio.run(service._fetch_all(city, pairs, "2026-12-10", ["G", "D", "C"], 180, len(pairs), noop))

    assert "ASE" not in cache.known_non_hsr(), "整城已有高铁站，安顺西不能被标黑"
    cache.close()


def test_failed_pair_never_becomes_negative(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """查询失败的线路不能当成「没高铁」的证据。"""
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("贵阳")
    pairs = _pair(service, "KQW", "ASE")

    async def boom(from_code, to_code, travel_date):
        raise RuntimeError("network gone")

    monkeypatch.setattr(service, "_get_od", boom)

    async def noop(_event: dict) -> None:
        return None

    asyncio.run(service._fetch_all(city, pairs, "2026-12-10", ["G", "D", "C"], 180, len(pairs), noop))

    assert cache.known_non_hsr() == set(), "抓取失败不等于没有高铁"
    cache.close()
