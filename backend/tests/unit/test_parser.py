"""解析器回归测试。

fixture 是线上真实响应（2026-12 抓取），一旦 12306 改字段，这里会最先亮红灯。
"""

from __future__ import annotations

import pytest

from app.core.errors import UpstreamChanged
from app.crawler.parser import (
    parse_discounts,
    parse_duration,
    parse_prices,
    parse_result,
    summarize,
)
from helpers import load_sample


def test_parse_duration():
    assert parse_duration("00:31") == 31
    assert parse_duration("11:28") == 688
    assert parse_duration("") == 0
    assert parse_duration("坏数据") == 0


def test_parse_prices_real_payload():
    # 深圳 → 广州南 的真实票串：商务 199.5 / 一等 99.5 / 二等 74.5
    raw = "9019950004M009950018O007450021O007453030"
    prices = parse_prices(raw)
    assert prices["商务座"] == 199.5
    assert prices["一等座"] == 99.5
    assert prices["二等座"] == 74.5


def test_parse_prices_ignores_garbage():
    assert parse_prices("") == {}
    assert parse_prices("XYZ") == {}


def test_parse_discounts_marks_only_flagged_seats():
    assert parse_discounts("90M0O0D0W0") == {}
    flagged = parse_discounts("99M0O0")
    assert "商务座" in flagged


def test_parse_result_from_fixture():
    sample = load_sample()
    trains = parse_result(sample["result"])
    assert trains, "样本应至少解析出一趟车"
    first = trains[0]
    assert first.code == "G1102"
    assert first.minutes == 31
    assert first.is_hsr
    assert first.seats["二等座"]["price"] == 74.5
    assert first.seats["二等座"]["left"] in {"有", "无", ""} or first.seats["二等座"]["left"].isdigit()


def test_parse_result_rejects_unknown_schema():
    broken = ["|".join(["x"] * 10)]
    with pytest.raises(UpstreamChanged):
        parse_result(broken)


def test_summarize_respects_threshold():
    trains = parse_result(load_sample()["result"])
    summary = summarize(trains, max_minutes=35)
    assert summary is not None
    assert summary["min_minutes"] <= 35
    assert summary["train_count"] == len([t for t in trains if t.minutes <= 35])

    assert summarize(trains, max_minutes=1) is None


def test_times_are_zero_padded():
    """时刻必须是零填充的 HH:MM。

    `first_dep` / `last_dep` 直接用字符串 min/max 求，一旦上游改成 "9:00"，
    "9:00" > "10:00" 会成立 —— 首末班车静默颠倒，界面上看不出来。
    """
    import re

    trains = parse_result(load_sample()["result"])
    assert trains, "样本应解析出车次"
    for t in trains:
        assert re.fullmatch(r"\d{2}:\d{2}", t.dep), f"{t.code} 出发时刻格式异常：{t.dep!r}"
        assert re.fullmatch(r"\d{2}:\d{2}", t.arr), f"{t.code} 到达时刻格式异常：{t.arr!r}"
