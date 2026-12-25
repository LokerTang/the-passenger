"""按真实查询热度调 SLA：样本门槛、排名分层、6 小时缓存与断网回落。

热度来自前端 analytics.ts 的匿名城市计数器（一个城市一个 Abacus 计数器），
build_queue 只读计数，不认人。没有样本或服务不可达时必须回退手工 SLA_DAYS。
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from app.repos.cache_repo import CacheRepo
from scripts import build_queue as bq

TODAY = date(2026, 12, 21)


HEAT_KEY_RE = re.compile(r"^[A-Za-z0-9_\-.]{3,64}$")


def test_heat_key_is_ascii_hex_accepted_by_abacus():
    """Abacus 的键只收 [A-Za-z0-9_-.]，中文必须转 ASCII；百分号编码会 400。"""
    assert bq.heat_key("深圳") == "city-e6b7b1e59cb3"
    assert bq.heat_key("深圳市") == "city-e6b7b1e59cb3", "「市」后缀与前端一致地去掉"
    assert bq.heat_key(" 上海 ") == "city-e4b88ae6b5b7"
    url = bq.heat_url("深圳")
    assert url == "https://abacus.jasoncameron.dev/get/the-passenger/city-e6b7b1e59cb3"
    assert "%" not in url and HEAT_KEY_RE.fullmatch(bq.heat_key("呼和浩特"))
    for city in bq.QUEUE:
        key = bq.heat_key(city)
        assert HEAT_KEY_RE.fullmatch(key), f"{city} 的键不符合 Abacus 规则：{key}"


def test_sla_from_heat_ranks_hot_cities_and_keeps_baseline_for_cold():
    # 非锁定城市里取 29 个有热度的：前 6 → T0(5)，7..18 → T1(7)，19..28 → T2(10)，第 29 → T3(13)
    cities = [c for c in bq.QUEUE if c not in bq.T0_PINNED][:29]
    heat = {c: (30 - i) * 10 for i, c in enumerate(cities)}
    sla = bq.sla_from_heat(heat)
    assert sla is not None
    assert all(sla[cities[i]] == bq.SLA_T0 == 5 for i in range(6))
    assert all(sla[cities[i]] == bq.SLA_T1 == 7 for i in range(6, 18))
    assert all(sla[cities[i]] == bq.SLA_T2 == 10 for i in range(18, 28))
    assert sla[cities[28]] == bq.SLA_T3 == 13
    # 没有热度记录的城市保留手工基线，而不是被直接降到 T3
    cold = [c for c in bq.QUEUE if c not in heat]
    assert cold, "队列里应还有没有计数的城市"
    for c in cold[:5]:
        assert sla[c] == bq.SLA_DAYS[c]


def test_sla_from_heat_requires_enough_sample():
    assert bq.sla_from_heat(None) is None
    assert bq.sla_from_heat({}) is None
    assert bq.sla_from_heat({"深圳": 5}) is None, "样本太小或只有一座城不调 SLA"
    assert bq.sla_from_heat({"深圳": 10, "北京": 10}) is None, "总量不足 30 不调 SLA"
    # 只有 3 座城有热度且都排前 6：都收紧到 T0；其余没热度的保留手工基线
    got = bq.sla_from_heat({"深圳": 20, "北京": 10, "上海": 1})
    assert got is not None
    assert got["深圳"] == got["北京"] == got["上海"] == bq.SLA_T0
    assert got["广州"] == bq.SLA_DAYS["广州"], "未记录热度的城市不被改动"


def test_heat_cannot_demote_pinned_t0_cities():
    """亲友五城哪怕热度垫底，也强制锁在 T0（5 天），不被热度排名放宽。"""
    heat = {c: 1000 for c in bq.QUEUE if c not in bq.T0_PINNED}
    for c in bq.T0_PINNED:
        heat[c] = 1
    sla = bq.sla_from_heat(heat)
    assert sla is not None
    assert all(sla[c] == bq.SLA_T0 == 5 for c in bq.T0_PINNED)


def test_pick_sla_accepts_heat_driven_map():
    """真实热度把某城放宽到 T3 后，它不再因为手工 T0 被优先刷。"""
    counts = {"北京": 20261216, "杭州": 20261211}  # 北京落后 5 天，杭州落后 10 天
    # 手工表：两城都 T0(5)：北京 5/5=1.0，杭州 10/5=2.0 → 杭州最急
    assert bq.pick_sla(counts, today=TODAY) == "杭州"
    heat_sla = dict(bq.SLA_DAYS)
    heat_sla["北京"] = 13  # 热度低 → 放宽到 T3(13 天)
    heat_sla["杭州"] = 5  # 热度高 → 收紧到 T0(5 天)
    assert bq.pick_sla(counts, today=TODAY, sla_map=heat_sla) == "杭州"
    heat_sla["北京"] = 5
    heat_sla["杭州"] = 13  # 杭州热度降、北京热 → 北京 0.8 > 杭州 0.615
    assert bq.pick_sla(counts, today=TODAY, sla_map=heat_sla) == "北京"


def test_fetch_heat_rejects_partial_results(monkeypatch):
    """任一城市读取失败就整体返回 None：部分样本不能当完整结果去覆盖缓存。"""

    def fake_read(city: str, ns: str, timeout: float):
        return None if city == "上海" else 10

    monkeypatch.setattr(bq, "_read_heat_one", fake_read)
    assert bq.fetch_heat(["深圳", "北京", "上海"]) is None
    assert bq.fetch_heat([]) == {}


def test_read_heat_one_retries_transient_failure(monkeypatch):
    import urllib.error

    attempts: list[int] = []

    class FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def read(self):
            return b'{"value": 5}'

    def fake_urlopen(url, timeout=0):
        attempts.append(1)
        if len(attempts) == 1:
            raise urllib.error.URLError("flaky")
        return FakeResp()

    monkeypatch.setattr(bq.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(bq.time, "sleep", lambda _s: None)
    assert bq._read_heat_one("深圳", bq.HEAT_NS, 1.0) == 5
    assert len(attempts) == 2, "瞬时错误应退避重试一次"


def test_load_heat_ewma_uses_incremental_delta_and_decay(monkeypatch, tmp_path: Path):
    """累计计数器只当基线：首轮不把历史累计当热度，之后按增量做 7 天指数衰减。"""
    import json
    import math

    cache = CacheRepo(tmp_path / "c.db")
    calls: list[list[str]] = []
    values = {"深圳": 40, "北京": 20}

    def fake_fetch(cities, ns=bq.HEAT_NS):
        calls.append(list(cities))
        return dict(values)

    monkeypatch.setattr(bq, "fetch_heat", fake_fetch)
    cities = ["深圳", "北京", "上海"]

    # 首轮只建基线：历史累计 40/20 不能直接当成本轮热度
    got = bq.load_heat(cities, cache=cache, now=1000.0)
    assert got == {} and len(calls) == 1
    assert json.loads(cache.get_meta(bq.HEAT_META_KEY)) == {"深圳": 40, "北京": 20, "上海": 0}
    assert cache.get_meta(bq.HEAT_META_AT) == "1000"

    # 6 小时内命中 meta 缓存，不重复联网
    assert bq.load_heat(cities, cache=cache, now=1000.0 + 3600) == {}
    assert len(calls) == 1

    # 过期后再读：delta = 55-40 / 30-20，首次分数为增量本身
    values.update({"深圳": 55, "北京": 30})
    t2 = 1000.0 + bq.HEAT_TTL_SECONDS + 1
    got2 = bq.load_heat(cities, cache=cache, now=t2)
    assert got2["深圳"] == 15.0 and got2["北京"] == 10.0
    assert "上海" not in got2
    assert len(calls) == 2

    # 再过 7 天（=τ）：旧分乘 e^-1，再加新增量（深圳 +10，北京 +0）
    values.update({"深圳": 65, "北京": 30})
    t3 = t2 + bq.HEAT_TAU_SECONDS
    got3 = bq.load_heat(cities, cache=cache, now=t3)
    assert got3["深圳"] == pytest.approx(15.0 / math.e + 10.0, rel=1e-6)
    assert got3["北京"] == pytest.approx(10.0 / math.e, rel=1e-6)

    # 网络失败：不改写基线/分数，原样沿用上次有效分
    before_raw = cache.get_meta(bq.HEAT_META_KEY)
    before_at = cache.get_meta(bq.HEAT_META_AT)

    def broken(cities, ns=bq.HEAT_NS):
        calls.append(list(cities))
        return None

    monkeypatch.setattr(bq, "fetch_heat", broken)
    stale = bq.load_heat(cities, cache=cache, now=t3 + bq.HEAT_TTL_SECONDS + 1)
    assert stale == pytest.approx(got3)
    assert cache.get_meta(bq.HEAT_META_KEY) == before_raw
    assert cache.get_meta(bq.HEAT_META_AT) == before_at

    # 从未成功过 → None，调用方用静态表
    cache.close()
    cache2 = CacheRepo(tmp_path / "c2.db")
    assert bq.load_heat(cities, cache=cache2, now=0.0) is None
    cache2.close()


def test_load_heat_counter_reset_counts_as_new_delta(monkeypatch, tmp_path: Path):
    """计数器被重置（当前值 < 基线）时把当前值当增量，不能负增长吃掉分数。"""
    cache = CacheRepo(tmp_path / "reset.db")
    values = {"深圳": 100, "北京": 50}

    def fake_fetch(cities, ns=bq.HEAT_NS):
        return dict(values)

    monkeypatch.setattr(bq, "fetch_heat", fake_fetch)
    cities = ["深圳", "北京"]
    assert bq.load_heat(cities, cache=cache, now=100.0) == {}
    values.update({"深圳": 8, "北京": 4})
    got = bq.load_heat(cities, cache=cache, now=100.0 + bq.HEAT_TTL_SECONDS + 1)
    assert got == {"深圳": 8.0, "北京": 4.0}
    cache.close()


def test_new_city_only_builds_baseline_no_spike(monkeypatch, tmp_path: Path):
    """新纳入热度集合的城市首轮只记基线，历史累计不能当增量冲进排行榜。"""
    cache = CacheRepo(tmp_path / "c3.db")
    values = {"深圳": 10, "北京": 5}

    def fake_fetch(cities, ns=bq.HEAT_NS):
        return {c: values.get(c, 0) for c in cities}

    monkeypatch.setattr(bq, "fetch_heat", fake_fetch)
    assert bq.load_heat(["深圳", "北京"], cache=cache, now=1000.0) == {}

    values.update({"深圳": 11, "上海": 500})
    t2 = 1000.0 + bq.HEAT_TTL_SECONDS + 1
    got = bq.load_heat(["深圳", "北京", "上海"], cache=cache, now=t2)
    assert got["深圳"] == pytest.approx(1.0)
    assert "上海" not in got, "新城市的 500 历史累计不能直接算作本轮热度"

    values.update({"上海": 503})
    got2 = bq.load_heat(["深圳", "北京", "上海"], cache=cache, now=t2 + bq.HEAT_TTL_SECONDS + 1)
    assert got2["上海"] == pytest.approx(3.0)
    cache.close()


def test_visit_stats_reads_same_city_keys_as_build_queue():
    import importlib.util

    root = Path(__file__).resolve().parents[3]
    spec = importlib.util.spec_from_file_location("visit_stats_key_test", root / "tools" / "visit_stats.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for city in bq.QUEUE:
        assert mod._city_key(city) == bq.heat_key(city), f"{city} 的计数键前后端不一致"
        assert mod.KEY_RE.fullmatch(mod._city_key(city))
    # 不合规的键（例如旧版未转义的中文）不发起请求、也不让脚本崩掉
    assert mod.read("the-passenger", "city-深圳", tries=0) == -1
