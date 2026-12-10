"""目的地代表站：选谁决定缓存键能不能命中。

12306 会把到达站扩展成整座城市，所以"选哪个站"不影响**结果**，
但决定了**缓存键**。选错一次就要重抓一整城的线路（实测南京 111 个候选
只命中 43 个）。这组测试守四条：

  1. 这个出发站查过的目的地站优先，哪怕它名字不像枢纽；
  2. 有缓存的站不受「无高铁」标记影响 —— 缓存是"确实查到过车"的硬证据；
  3. 只有这样才剪枝：整城都标了无高铁，且这个出发站没查过它的任何站；
  4. 缓存优先只看**本出发站**的数据，别城的缓存不能拿来当依据。
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from app.services import reach_service as rs

from helpers import make_service

DATE = "2026-12-10"


def _reps(service, origin_code: str, max_minutes: int = 180) -> dict[str, str]:
    origin = service.repo.get(origin_code)
    assert origin is not None
    city = service.repo.resolve_city("贵阳")
    pairs = service._build_pairs(city, [origin], max_minutes)
    return {d.city_norm: d for _, d, _ in pairs}


def test_cached_destination_beats_name_hub(tmp_path: Path):
    """安顺西按名字是最像枢纽的（城市名+方位），但历史查的是安顺站。"""
    repo, cache, service = make_service(tmp_path)
    cache.put_od("KQW", "ASW", DATE, ["x"])

    reps = _reps(service, "KQW")

    assert "安顺" in reps, "安顺应在贵阳 3 小时可达范围内"
    assert reps["安顺"].code == "ASW", f"应沿用查过的安顺站，实际 {reps['安顺'].name}"
    cache.close()


def test_non_hsr_does_not_evict_cached_destination(tmp_path: Path):
    """有缓存的站不能被「无高铁」标记挤掉。

    这正是 12-09 那次事故的形态：安顺西被误标成无高铁，代表站退化到
    从未抓过的关岭，安顺整城在 4h/5h 离线包里静默消失。
    """
    repo, cache, service = make_service(tmp_path)
    cache.put_od("KQW", "ASW", DATE, ["x"])
    cache.mark_hsr(["ASW"], False)

    reps = _reps(service, "KQW")

    assert reps["安顺"].code == "ASW", "缓存证据应压过可能被误标的负标记"
    cache.close()


def test_city_pruned_only_without_any_cache(tmp_path: Path):
    """整城都标了无高铁，但只要有缓存就不能剪。"""
    repo, cache, service = make_service(tmp_path)
    origin = repo.get("KQW")
    assert origin is not None
    city = repo.resolve_city("贵阳")
    settings = service.settings

    by_city: dict[str, list[str]] = defaultdict(list)
    for station, _ in repo.candidates(city, 180, settings.avg_speed_kmh, settings.distance_factor, None):
        by_city[station.city_norm].append(station.code)

    assert "安顺" in by_city and "六盘水" in by_city, "测试前提：两城都在 3 小时半径内"
    cache.mark_hsr(by_city["安顺"], False)
    cache.mark_hsr(by_city["六盘水"], False)
    # 只给六盘水留下缓存证据
    cache.put_od("KQW", "UMW", DATE, ["x"])

    reps = _reps(service, "KQW")

    assert "安顺" not in reps, "整城无高铁且无缓存，应被剪掉"
    assert reps.get("六盘水", None) is not None, "有缓存的城不能被剪"
    assert reps["六盘水"].code == "UMW"
    cache.close()


def test_remembered_rep_wins_without_cache(tmp_path: Path):
    """记住的代表站要压过"名字像枢纽"的排序，否则每轮都可能换站。"""
    repo, cache, service = make_service(tmp_path)
    # 模拟"这个库已经跑过一轮"：否则首次运行会按规则版本清空代表站
    cache.set_meta("rep_rule", rs.REP_RULE_VERSION)
    cache.set_reps({"安顺": "ASW"})

    reps = _reps(service, "KQW")

    assert reps["安顺"].code == "ASW", "已记住的代表站不该被名字规则换掉"
    cache.close()


def test_rule_version_change_clears_stale_state(tmp_path: Path):
    """升 REP_RULE_VERSION 必须真的触发一次清洗，否则脏标记会一直留着。

    12-09 那次修复靠的就是这一条：规则升到 v5 后，存量客户端里被误标的
    「无高铁」和漂移过的代表站要一起作废，否则修了代码但数据还是脏的。
    """
    repo, cache, service = make_service(tmp_path)
    cache.set_meta("rep_rule", "hub-first-v4")  # 旧版本
    cache.set_reps({"安顺": "GLE"})  # 漂移过的代表站（关岭）
    cache.mark_hsr(["ASW", "ASE"], False)  # 误标的负标记

    _reps(service, "KQW")

    assert cache.known_non_hsr() == set(), "规则版本变更后，历史负标记必须清空重学"
    assert cache.get_meta("rep_rule") == rs.REP_RULE_VERSION
    assert cache.get_reps().get("安顺") != "GLE", "漂移的代表站应被重新选出"
    cache.close()


def test_cache_priority_is_scoped_to_origin(tmp_path: Path):
    """别城的缓存不能当本出发站的依据，否则会选到一个从未查过的组合。"""
    repo, cache, service = make_service(tmp_path)
    # 昆明南查过安顺西，与贵阳北无关
    cache.put_od("KOM", "ASE", DATE, ["x"])

    reps = _reps(service, "KQW")

    assert reps["安顺"].code == "ASE", "贵阳北没有缓存，应回到名字规则（安顺西）"
    cache.close()


def test_one_rep_per_city(tmp_path: Path):
    """一座城市只能有一个代表站；多一个就是多一整城请求。"""
    repo, cache, service = make_service(tmp_path)
    origin = repo.get("KQW")
    assert origin is not None
    city = repo.resolve_city("贵阳")

    pairs = service._build_pairs(city, [origin], 300)
    per_city: dict[str, int] = defaultdict(int)
    for _, dest, _ in pairs:
        per_city[dest.city_norm] += 1

    assert per_city, "应至少构造出一条线路"
    assert max(per_city.values()) == 1, f"单城出现多个代表站：{ {k: v for k, v in per_city.items() if v > 1} }"
    assert len(pairs) <= service.settings.max_pairs
    assert rs.MAX_TRAINS_PER_STATION >= 1  # 常量仍在（防止被误删后静默改变展示口径）
    cache.close()
