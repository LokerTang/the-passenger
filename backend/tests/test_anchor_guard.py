"""入口站防线：不办客的死站会把整座城市静默清零。

实测背景：
    * 12306 按「同城组」扩展出发站 —— 济南西 / 济南 / 济南东 / 长清
      查同一目的地，返回 70 趟、车次差集为 0，用哪个当入口都一样；
    * 但蔺家楼 / 常庄 / 历城 这类站查出去是 0 趟。一旦它们被当成入口，
      整座城市所有方向都会变成不可达 —— 不是变少，是归零。
    * 原实现兜底是 `return ranked[:1]`（站名排序第一个），完全不验证。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import reach_service as rs

from test_probe_cache_version import _service


def test_dead_anchor_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """排在前面的站查不出车时，要继续试下一个，而不是直接用它。"""
    repo, cache, service = _service(tmp_path)
    city = repo.resolve_city("石家庄")
    assert city is not None

    score = service._hub_name_score(city)
    ranked = sorted(city.stations, key=score)
    dead1, dead2 = ranked[0], ranked[1]
    alive = ranked[2]
    other = ranked[3] if len(ranked) > 3 else ranked[0]

    calls: list[str] = []

    async def fake_get_od(from_code: str, to_code: str, travel_date: str):
        calls.append(from_code)
        return ((from_code,), None, False)

    def fake_parse(raw):
        src = raw[0]
        if src in (dead1.code, dead2.code):
            return []  # 死站：什么都不发
        # alive 能触发同城扩展：返回里带上了另一个同城站
        return [SimpleNamespace(is_hsr=True, from_code=alive.code) for _ in range(10)] + [
            SimpleNamespace(is_hsr=True, from_code=other.code) for _ in range(2)
        ]

    monkeypatch.setattr(rs, "parse_result", fake_parse)
    monkeypatch.setattr(service, "_get_od", fake_get_od)

    picked = asyncio.run(service._pick_origin_stations(city, "2026-12-10"))

    assert [s.code for s in picked] == [alive.code], (
        f"应跳过死站选到 {alive.name}，实际 {[s.name for s in picked]}"
    )
    # 前三个候选都要试过：两个死站 + 一个可用站
    assert set(calls[: 2 * len(rs.PROBE_HUBS)]) == {dead1.code, dead2.code}
    assert calls.count(alive.code) == len(rs.PROBE_HUBS)
    cache.close()


def test_all_dead_anchors_do_not_crash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """所有候选都查不出车时，仍要返回一个站让主流程继续，并且不无限重试。"""
    repo, cache, service = _service(tmp_path)
    city = repo.resolve_city("济南")
    assert city is not None

    calls: list[str] = []

    async def fake_get_od(from_code: str, to_code: str, travel_date: str):
        calls.append(from_code)
        return ((), None, False)

    monkeypatch.setattr(rs, "parse_result", lambda raw: [])
    monkeypatch.setattr(service, "_get_od", fake_get_od)

    picked = asyncio.run(service._pick_origin_stations(city, "2026-12-10"))

    assert len(picked) == 1, "必须仍返回一个入口站，否则整次查询直接失败"
    # 最多试 ANCHOR_TRIES 个候选，不能把 17 个站全试一遍
    assert len(set(calls)) <= rs.ANCHOR_TRIES
    assert len(calls) <= rs.ANCHOR_TRIES * len(rs.PROBE_HUBS)
    cache.close()
