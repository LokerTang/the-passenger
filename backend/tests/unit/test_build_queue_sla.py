"""build_queue 的分层 SLA 调度（v0.4.1 后数据覆盖的关键口径）。

背景：29 城 5h 档全部刷到最新需要 ~6087 次请求，而每小时 1 轮历史供给只有
~2600 次/天；均匀地按「绝对最旧」轮转只会让所有城市一起越来越旧。
分层 SLA（热门每日 / 省会 2 天 / 长尾 4–7 天）+ 预算 280（单轮刷完最大城）
把需求压到供给以下，并按「逾期比例」排优先级。
"""
from __future__ import annotations

from datetime import date

import json

from scripts.build_queue import (
    DEFAULT_SLA_DAYS,
    QUEUE,
    SLA_DAYS,
    freshness,
    pick_sla,
)

TODAY = date(2026, 12, 17)


def test_sla_map_covers_every_queue_city():
    """队列里每座城都必须有明确 SLA，不能靠默认值悄悄降级。"""
    assert set(QUEUE) <= set(SLA_DAYS)
    assert all(v >= 1 for v in SLA_DAYS.values())
    assert SLA_DAYS["深圳"] == 1, "首页默认城市必须每天新鲜"
    assert DEFAULT_SLA_DAYS >= 1


def test_pick_sla_takes_most_overdue_ratio():
    """先刷「逾期比例」最大的城，而不是绝对最旧的城。"""
    counts = {
        "深圳": 20261216,  # 落后 1 天 / SLA 1 = 1.0
        "济南": 20261213,  # 落后 4 天 / SLA 2 = 2.0  ← 最超期
        "兰州": 20261211,  # 落后 6 天 / SLA 4 = 1.5
    }
    assert pick_sla(counts, today=TODAY) == "济南"


def test_pick_sla_tie_prefers_hot_city():
    """逾期比例相同（都是 2.0）时，SLA 更短的热门城市优先。"""
    counts = {
        "深圳": 20261215,  # 落后 2 天 / SLA 1 = 2.0
        "济南": 20261213,  # 落后 4 天 / SLA 2 = 2.0
    }
    assert pick_sla(counts, today=TODAY) == "深圳"


def test_pick_sla_returns_none_when_all_in_window():
    """所有城都还没到 SLA 就返回 None，定时任务不该为刷而刷。"""
    counts = {
        "深圳": 20261217,  # 落后 0 < 1
        "济南": 20261216,  # 落后 1 < 2
        "兰州": 20261214,  # 落后 3 < 4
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
