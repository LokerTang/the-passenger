"""多城市解析回归：用真实响应覆盖不同城市/车种/字段组合。

单份 fixture 撑不住 12306 改字段的风险；这里把本地缓存抽样出的多城响应
（由 scripts/gen_parse_fixtures.py 生成）逐个解析，任何结构性变化都会亮红灯。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.errors import UpstreamChanged
from app.crawler.parser import parse_result

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "multicity"
FILES = sorted(FIXTURES.glob("*.json"))


def test_fixtures_exist():
    assert FILES, "缺少多城 fixture，请运行 scripts/gen_parse_fixtures.py"


@pytest.mark.parametrize("path", FILES, ids=[p.stem for p in FILES])
def test_parse_city(path: Path):
    doc = json.loads(path.read_text(encoding="utf-8"))
    total = 0
    for pair in doc["pairs"]:
        items = pair["items"]
        assert items and all(isinstance(x, str) for x in items)
        try:
            trains = parse_result(items)
        except UpstreamChanged as exc:
            pytest.fail(f"{doc['city']} {pair['from']}->{pair['to']} 字段结构变化：{exc}")
        for t in trains:
            # 解析出来的车次必须自洽，否则时长/车种会污染等时圈。
            # 注意：parser 会返回全部车种（含普速 V/K/T 等），G/D/C 过滤在 service 层，
            # 所以这里只校验结构，不限制车种首字母。
            assert t.code and t.code[0].isalpha()
            assert t.minutes > 0
            assert t.to_code
        total += len(trains)
    assert total > 0, f"{doc['city']} 一个车次都没解析出来"
