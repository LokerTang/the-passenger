"""build_queue 的分层 SLA 调度（v0.4.1 后数据覆盖的关键口径）。

背景：29 城 5h 档全部刷到最新需要 ~6087 次请求，而每小时 1 轮历史供给只有
~2600 次/天；均匀地按「绝对最旧」轮转只会让所有城市一起越来越旧。
分层 SLA（T0 5 天 / T1 7 天 / T2 10 天 / T3 13 天，亲友五城锁 T0）+ 预算 280（单轮刷完最大城）
把需求压到供给以下，并按「逾期比例」排优先级。
"""
from __future__ import annotations

from datetime import date

import json

from scripts.build_queue import (
    DEFAULT_SLA_DAYS,
    QUEUE,
    SLA_DAYS,
    SLA_T0,
    SLA_T1,
    SLA_T2,
    SLA_T3,
    SLA_TIER_DAYS,
    T0_PINNED,
    freshness,
    pick_sla,
)

TODAY = date(2026, 12, 17)


def test_sla_map_covers_every_queue_city():
    """队列里每座城都必须有明确 SLA，不能靠默认值悄悄降级。"""
    assert SLA_TIER_DAYS == (5, 7, 10, 13)
    assert DEFAULT_SLA_DAYS == SLA_T2 == 10
    assert set(QUEUE) <= set(SLA_DAYS)
    assert all(v in SLA_TIER_DAYS for v in SLA_DAYS.values())
    assert SLA_DAYS["深圳"] == SLA_T0 == 5, "首页默认城市必须最优先"
    # 亲友五城（含原先只在库里、未进队列的邵阳/常州）固定在 T0
    assert set(T0_PINNED) == {"深圳", "济南", "邵阳", "常州", "西安"}
    assert set(T0_PINNED) <= set(QUEUE), "锁 T0 的城市必须进调度队列，否则锁了也没人刷"
    assert all(SLA_DAYS[c] == SLA_T0 for c in T0_PINNED)


def test_pick_sla_takes_most_overdue_ratio():
    """先刷「逾期比例」最大的城，而不是绝对最旧的城。"""
    counts = {
        "深圳": 20261212,  # 落后 5 天 / SLA 5 = 1.0
        "济南": 20261209,  # 落后 8 天 / SLA 5 = 1.6  ← 最超期
        "兰州": 20261203,  # 落后 14 天 / SLA 10 = 1.4（更旧但不是最该刷）
    }
    assert pick_sla(counts, today=TODAY) == "济南"


def test_pick_sla_tie_prefers_hot_city():
    """逾期比例相同（都是 1.0）时，SLA 更短的热门城市优先。"""
    counts = {
        "深圳": 20261212,  # 落后 5 天 / SLA 5 = 1.0
        "武汉": 20261210,  # 落后 7 天 / SLA 7 = 1.0
    }
    assert pick_sla(counts, today=TODAY) == "深圳"


def test_pick_sla_returns_none_when_all_in_window():
    """所有城都还没到 SLA 就返回 None，定时任务不该为刷而刷。"""
    counts = {
        "深圳": 20261217,  # 落后 0 < 5
        "济南": 20261216,  # 落后 1 < 5
        "兰州": 20261214,  # 落后 3 < 10
    }
    assert pick_sla(counts, today=TODAY) is None


def test_pick_sla_skips_manual_and_missing_cities():
    """skip 的城不挑；没有静态数据的城（未导出/远西）不参与。"""
    counts = {
        "深圳": 20261210,  # 很旧但被手动 skip
        "济南": 20261216,  # 未超 SLA
    }
    assert pick_sla(counts, skip={"深圳"}, today=TODAY) is None
    # 队列里的远西城市没有静态数据 → 不参与也不会误报
    counts2 = {"深圳": 20261210}
    assert pick_sla(counts2, today=TODAY) == "深圳"


def test_freshness_null_reference_date_counts_as_today(tmp_path):
    """reference_date=null 表示全是当天新抓的数据，必须按今天入库。

    以前这里直接跳过：刚刷完的城从 counts 里消失，--by sla/freshness 把它们
    当作「没静态数据」永久跳过，再也不会刷新。
    """
    (tmp_path / "南昌.json").write_text(
        json.dumps({"3": {"reference_date": None}}), encoding="utf-8"
    )
    (tmp_path / "兰州.json").write_text(
        json.dumps({"3": {"reference_date": "2026-12-10"}}), encoding="utf-8"
    )
    fresh = freshness(tmp_path, today=TODAY)
    assert fresh["南昌"] == 20261217
    assert fresh["兰州"] == 20261210
    # 空参考日期的城刚刷过，不再被 SLA 选中
    assert pick_sla({"南昌": fresh["南昌"]}, today=TODAY) is None


def test_pick_sla_tie_rotates_away_from_recently_attempted():
    """逾期比例/SLA/落后天数全相同，刚跑过的城让位给没跑过的。"""
    counts = {"厦门": 20261216, "昆明": 20261216, "福州": 20261216}
    day = date(2026, 12, 23)
    # 没有尝试记录时按 QUEUE 顺序选厦门
    assert pick_sla(counts, today=day) == "厦门"
    # 厦门刚跑过 → 轮到队里下一座没跑过的（厦门在 QUEUE 里排 13，昆明 14）
    refreshed = pick_sla(counts, today=day, last_attempted={"厦门": 1000.0})
    assert refreshed == "昆明"
    # 三座都跑过：尝试时间最久远的厦门优先
    rotated = pick_sla(
        counts,
        today=day,
        last_attempted={"厦门": 1000.0, "昆明": 2000.0, "福州": 3000.0},
    )
    assert rotated == "厦门"


def test_pinned_cities_stay_t0_under_heat_ranking_after_queue_inclusion():
    """热度把亲友五城排到最后也照样锁 T0；其余城市按 5/7/10/13 四档排名。"""
    from scripts.build_queue import sla_from_heat

    others = [c for c in QUEUE if c not in T0_PINNED]
    heat = {c: 1000 - i for i, c in enumerate(others)}
    for c in T0_PINNED:
        heat[c] = 1
    sla = sla_from_heat(heat)
    assert sla is not None
    assert all(sla[c] == SLA_T0 for c in T0_PINNED)
    assert all(sla[others[i]] == SLA_T0 for i in range(6))
    assert all(sla[others[i]] == SLA_T1 for i in range(6, 18))
    assert all(sla[others[i]] == SLA_T2 for i in range(18, 28))
    assert all(sla[others[i]] == SLA_T3 for i in range(28, len(others)))
    assert SLA_T1 == 7 and SLA_T2 == 10 and SLA_T3 == 13
