"""结果缓存的键与失效规则。

`reach_cache` 是"同一组参数在两小时内不重算"的依据。它的键一旦口径不对，
用户会拿到一份残缺的旧结果，而且看不出哪里错（12-09 贵阳 4h 比 3h 少 10 站
就是这批旧键造成的）。这组测试守四条：

  1. 键里必须有口径版本、城市、入口站、时长、日期、车种；
  2. **车种顺序不影响语义**，就不能拼出两个键（同一次查询白抓两遍）；
  3. TTL 到了必须失效；
  4. 被限流的那一轮**不能写缓存** —— 否则用户两小时内反复看到残缺结果。
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from app.core.errors import BudgetExhausted, UpstreamBlocked
from app.crawler.parser import DEFAULT_TRAIN_TYPES
from app.services import reach_service as rs

from helpers import make_service, noop_emit

KEY_RE = re.compile(r"^v\d+\|[^|]+\|[^|]+\|\d+\|\d{4}-\d{2}-\d{2}\|[XGTKDC]+$")


class _Stop(Exception):
    """拿到缓存键就中止，避免真的发请求。"""


def _capture_key(service, cache, types: list[str]) -> str:
    captured: list[str] = []

    def fake_get_reach(key: str, ttl: int):
        captured.append(key)
        raise _Stop

    original = cache.get_reach
    cache.get_reach = fake_get_reach  # type: ignore[assignment]
    try:
        with pytest.raises(_Stop):
            asyncio.run(service.search("深圳", 120, None, types, False, noop_emit))
    finally:
        cache.get_reach = original  # type: ignore[assignment]
    assert captured, "没有走到结果缓存查询"
    return captured[0]


def test_key_shape_carries_all_dimensions(tmp_path: Path):
    repo, cache, service = make_service(tmp_path)
    key = _capture_key(service, cache, list(DEFAULT_TRAIN_TYPES))

    assert KEY_RE.match(key), f"缓存键结构不对：{key}"
    assert key.endswith("|XGTKDC"), "默认车种口径为 X/G/T/K/D/C（v18）"
    cache.close()


def test_train_type_order_does_not_change_key(tmp_path: Path):
    """["G","D"] 和 ["D","G"] 语义相同，必须是同一个键。

    否则同一次查询因为前端传参顺序不同就各抓一遍，既慢又多占一份缓存。
    """
    repo, cache, service = make_service(tmp_path)

    first = _capture_key(service, cache, ["G", "D"])
    second = _capture_key(service, cache, ["D", "G"])
    repeated = _capture_key(service, cache, ["G", "D", "G"])

    assert first == second, f"车种顺序影响了缓存键：{first} vs {second}"
    assert repeated == first, f"重复车种不应改变缓存键：{repeated} vs {first}"
    cache.close()


def test_train_types_change_key(tmp_path: Path):
    """车种集合不同就是不同口径，不能共用同一个键。"""
    _repo, cache, service = make_service(tmp_path)
    key_g = _capture_key(service, cache, ["G"])
    key_gdc = _capture_key(service, cache, list(DEFAULT_TRAIN_TYPES))
    assert key_g.endswith("|G") and key_gdc.endswith("|XGTKDC")
    assert key_g != key_gdc
    cache.close()


def test_ttl_expires(tmp_path: Path):
    _repo, cache, _service = make_service(tmp_path)
    cache.put_reach("v18|测试市|ABC|180|2026-12-10|XGTKDC", {"points": []})

    assert cache.get_reach("v18|测试市|ABC|180|2026-12-10|XGTKDC", 3600) is not None
    assert cache.get_reach("v18|测试市|ABC|180|2026-12-10|XGTKDC", -1) is None, "TTL 到点必须失效"
    cache.close()


def _origin_code_for(service, repo, city_name: str) -> str:
    """离线选站结果（与缓存优先分支同口径）：测试里预置键时用。"""
    city = repo.resolve_city(city_name)
    return sorted(city.stations, key=service._hub_name_score(city))[0].code


def test_force_refresh_ignores_cached_result(tmp_path: Path):
    repo, cache, service = make_service(tmp_path, offline=True)
    date = service.normalize_date(None)
    city_name = repo.resolve_city("深圳").name
    origin_code = _origin_code_for(service, repo, "深圳")
    cache.set_origin_hint(city_name, origin_code)
    key = f"v18|{city_name}|{origin_code}|120|{date}|XGTKDC"
    cache.put_reach(key, {"points": [{"name": "伪造结果"}], "stats": {"station_count": 1}})

    assert cache.get_reach(key, 3600) is not None  # 前提：缓存里确实有

    result = asyncio.run(service.search("深圳", 120, None, list(DEFAULT_TRAIN_TYPES), True, noop_emit))

    assert result["stats"]["cached"] is False, "force_refresh 不该返回缓存结果"
    assert all(p["name"] != "伪造结果" for p in result["points"])
    # v18：一次抓取覆盖五档，强制刷新会把五档缓存都重写，不留旧档位的假结果
    for tier in (60, 120, 180, 240, 300):
        stored = cache.get_reach(f"v18|{city_name}|{origin_code}|{tier}|{date}|XGTKDC", 3600)
        assert stored is not None, f"{tier} 档应被重写"
        assert all(p["name"] != "伪造结果" for p in stored["points"]), f"{tier} 档残留旧结果"
    cache.close()


def test_origin_hint_changes_cache_key(tmp_path: Path):
    """v18：入口站进入缓存键。换了入口站必须命中新键（旧入口的结果不再复用）。"""
    repo, cache, service = make_service(tmp_path)
    city = repo.resolve_city("深圳")
    date = service.normalize_date(None)
    cache.set_origin_hint(city.name, "OLD")
    cache.put_reach(
        f"v18|{city.name}|OLD|180|{date}|XGTKDC",
        {"points": [{"name": "旧入口结果"}], "stats": {"station_count": 1}},
    )

    captured: list[str] = []

    class _Stop(Exception):
        pass

    def fake_get_reach(key: str, ttl: int):
        captured.append(key)
        raise _Stop

    cache.get_reach = fake_get_reach  # type: ignore[assignment]
    cache.set_origin_hint(city.name, "NEW")
    with pytest.raises(_Stop):
        asyncio.run(service.search("深圳", 180, None, list(DEFAULT_TRAIN_TYPES), False, noop_emit))
    assert captured, "换了入口站仍应查询缓存"
    assert "|NEW|" in captured[0], f"缓存键必须带当前入口站：{captured[0]}"
    assert "|OLD|" not in captured[0], "不能用旧入口站的键命中"
    cache.close()


def test_blocked_run_is_not_cached(tmp_path: Path):
    """被限流时只查了几条线路，这份残缺结果绝不能进缓存。"""
    repo, cache, service = make_service(tmp_path)

    async def fake_get_od(from_code: str, to_code: str, travel_date: str):
        raise UpstreamBlocked("blocked")

    service._get_od = fake_get_od  # type: ignore[assignment]

    result = asyncio.run(service.search("深圳", 120, None, list(DEFAULT_TRAIN_TYPES), False, noop_emit))

    assert result["stats"]["blocked"] is True
    date = service.normalize_date(None)
    city_name = repo.resolve_city("深圳").name
    origin_code = _origin_code_for(service, repo, "深圳")
    # v18：一次抓取会写五档，被限流时哪一档都不能落缓存（残缺结果会污染 TTL 内的换档查询）
    for tier in (60, 120, 180, 240, 300):
        key = f"v18|{city_name}|{origin_code}|{tier}|{date}|XGTKDC"
        assert cache.get_reach(key, 3600) is None, f"{tier} 档限流结果不能写进结果缓存"
    cache.close()


def test_budget_exhausted_run_is_not_cached(tmp_path: Path):
    """预算用尽的半截结果同样不能写缓存（v16 会连写五档，污染面更大）。

    build_snapshot 一轮只有 130 个请求预算，5 小时扫描动辄 200+ 组；
    如果半截结果进了 reach_cache，2 小时内桌面查询或离线导出会直接命中它，
    整座城市导出点数缩水。
    """
    repo, cache, service = make_service(tmp_path)

    async def fake_get_od(from_code: str, to_code: str, travel_date: str):
        raise BudgetExhausted("budget")

    service._get_od = fake_get_od  # type: ignore[assignment]
    result = asyncio.run(service.search("深圳", 180, None, list(DEFAULT_TRAIN_TYPES), False, noop_emit))
    assert result["stats"]["budget_exhausted"] is True
    date = service.normalize_date(None)
    city_name = repo.resolve_city("深圳").name
    origin_code = _origin_code_for(service, repo, "深圳")
    for tier in (60, 120, 180, 240, 300):
        assert cache.get_reach(f"v18|{city_name}|{origin_code}|{tier}|{date}|XGTKDC", 3600) is None, (
            f"预算耗尽的 {tier} 档残缺结果不能写进缓存"
        )
    cache.close()


def test_key_version_prefix_matches_constant():
    """版本前缀写死在 f-string 里，容易被漏改 —— 至少保证它长得对。"""
    source = Path(rs.__file__).read_text(encoding="utf-8")
    found = re.findall(r'cache_key = f"(v\d+)\|', source)
    assert found, "没找到结果缓存键的版本前缀"
    assert len(set(found)) == 1, f"同一函数里出现多个版本前缀：{found}"
