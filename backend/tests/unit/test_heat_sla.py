"""按真实查询热度调 SLA：样本门槛、排名分层、6 小时缓存与断网回落。

热度来自前端 analytics.ts 的匿名城市计数器（一个城市一个 Abacus 计数器），
build_queue 只读计数，不认人。没有样本或服务不可达时必须回退手工 SLA_DAYS。
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from app.repos.cache_repo import CacheRepo
from scripts import build_queue as bq

TODAY = date(2026, 12, 21)


def test_heat_url_encoding_matches_frontend():
    url = bq.heat_url("深圳")
    assert url.startswith("https://abacus.jasoncameron.dev/get/the-passenger/city-")
    assert "city-%E6%B7%B1%E5%9C%B3" in url, "中文城市名按 UTF-8 百分号编码"


def test_sla_from_heat_ranks_hot_cities_and_keeps_baseline_for_cold():
    # 29 个有热度城市：前 6 → 1 天，7..18 → 2 天，19..28 → 4 天，第 29 → 7 天
    cities = list(bq.QUEUE)[:29]
    heat = {c: (30 - i) * 10 for i, c in enumerate(cities)}
    sla = bq.sla_from_heat(heat)
    assert sla is not None
    assert all(sla[cities[i]] == 1 for i in range(6))
    assert all(sla[cities[i]] == 2 for i in range(6, 18))
    assert all(sla[cities[i]] == 4 for i in range(18, 28))
    assert sla[cities[28]] == 7
    # 没有热度记录的城市保留手工基线，而不是被直接降到 7 天
    cold = [c for c in bq.QUEUE if c not in heat]
    assert cold, "队列里应还有没有计数的城市"
    for c in cold[:5]:
        assert sla[c] == bq.SLA_DAYS[c]


def test_sla_from_heat_requires_enough_sample():
    assert bq.sla_from_heat(None) is None
    assert bq.sla_from_heat({}) is None
    assert bq.sla_from_heat({"深圳": 5}) is None, "样本太小或只有一座城不调 SLA"
    assert bq.sla_from_heat({"深圳": 10, "北京": 10}) is None, "总量不足 30 不调 SLA"
    # 只有 3 座城有热度且都排前 6：都收紧到 1 天；其余没热度的保留手工基线
    got = bq.sla_from_heat({"深圳": 20, "北京": 10, "上海": 1})
    assert got is not None
    assert got["深圳"] == got["北京"] == got["上海"] == 1
    assert got["广州"] == bq.SLA_DAYS["广州"], "未记录热度的城市不被改动"


def test_pick_sla_accepts_heat_driven_map():
    """真实热度把某城降到 7 天后，它不再因为手工 SLA=1 被优先刷。"""
    counts = {"深圳": 20261220, "杭州": 20261215}  # 深圳落后 1 天，杭州落后 6 天
    # 手工表：深圳 SLA=1 逾期 1.0；杭州 SLA=1 逾期 6.0 → 杭州最急
    assert bq.pick_sla(counts, today=TODAY) == "杭州"
    heat_sla = dict(bq.SLA_DAYS)
    heat_sla["深圳"] = 7  # 热度低 → 放宽到 7 天
    heat_sla["杭州"] = 1  # 热度高 → 收紧到 1 天
    assert bq.pick_sla(counts, today=TODAY, sla_map=heat_sla) == "杭州"
    heat_sla["深圳"] = 1
    heat_sla["杭州"] = 7  # 杭州热度降、深圳热
    assert bq.pick_sla(counts, today=TODAY, sla_map=heat_sla) == "深圳"


def test_load_heat_caches_and_falls_back(monkeypatch, tmp_path: Path):
    cache = CacheRepo(tmp_path / "c.db")
    calls: list[list[str]] = []

    def fake_fetch(cities, ns=bq.HEAT_NS):
        calls.append(list(cities))
        return {"深圳": 40, "北京": 20}

    monkeypatch.setattr(bq, "fetch_heat", fake_fetch)
    cities = ["深圳", "北京", "上海"]

    got = bq.load_heat(cities, cache=cache, now=1000.0)
    assert got == {"深圳": 40, "北京": 20}
    assert len(calls) == 1
    # 6 小时内命中 meta 缓存，不重复联网
    got2 = bq.load_heat(cities, cache=cache, now=1000.0 + 3600)
    assert got2 == got and len(calls) == 1
    assert cache.get_meta(bq.HEAT_META_AT) == "1000"

    # 过期后网络失败：回落到上次成功值
    def broken(cities, ns=bq.HEAT_NS):
        calls.append(list(cities))
        return None

    monkeypatch.setattr(bq, "fetch_heat", broken)
    stale = bq.load_heat(cities, cache=cache, now=1000.0 + bq.HEAT_TTL_SECONDS + 1)
    assert stale == got and len(calls) == 2

    # 从未成功过 → None，调用方用静态表
    cache.close()
    cache2 = CacheRepo(tmp_path / "c2.db")
    assert bq.load_heat(cities, cache=cache2, now=0.0) is None
    cache2.close()


def test_visit_stats_reads_same_city_keys_as_build_queue():
    import urllib.parse

    key = bq.heat_key("深圳")
    assert urllib.parse.quote(key, safe="") == "city-%E6%B7%B1%E5%9C%B3"
