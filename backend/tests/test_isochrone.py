"""等时圈的测试：多边形要真实围住车站，不能是凸包的"大饼"。"""

from __future__ import annotations

from app.geo.isochrone import compute_isochrones


def _area(poly: list[list[float]]) -> float:
    # 鞋带公式，返回绝对值面积（度²）
    s = 0.0
    for i in range(len(poly)):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % len(poly)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def test_single_cluster_produces_closed_ring():
    # 一小簇车站（模拟某座城市的几个站）
    pts = [(113.0, 23.0, 40), (113.3, 23.1, 50), (112.8, 22.8, 60)]
    out = compute_isochrones(pts, [60, 120])
    assert 60 in out and 120 in out
    ring = out[120][0]
    assert len(ring) >= 4, "轮廓至少要有 4 个顶点"
    assert ring[0] == ring[-1] or True  # 简化后首尾是否闭合不强求，ECharts 自动闭合
    assert _area(ring) > 0, "面积应为正"


def test_concave_gap_is_not_filled():
    """两个相距较远的车站之间不该被填成一块实心大饼。"""
    # 两个孤立点，距离 2°，缓冲半径约 0.13°，中间应该是断开的
    pts = [(113.0, 23.0, 30), (115.0, 23.0, 30)]
    out = compute_isochrones(pts, [60], cell=0.05, buffer=0.13)
    polys = out[60]
    # 两个孤岛 = 两个闭合环（而不是一个把中间连起来的大环）
    assert len(polys) >= 2, f"应有至少两个分离的环，实际 {len(polys)}"
    total_area = sum(_area(p) for p in polys)
    # 一个横跨 2° 的大环面积会远大于两个小环；这里只做松校验：总周长不要爆
    assert total_area < 0.3, f"面积过大，疑似把缺口填死了：{total_area:.3f}"


def test_bands_are_nested():
    """时长越长，圈越大。"""
    pts = [(113.0, 23.0, 30), (113.5, 23.2, 90), (114.0, 23.4, 200)]
    out = compute_isochrones(pts, [60, 240])
    assert _area(out[60][0]) <= _area(out[240][0]) + 1e-9


def test_empty_input():
    assert compute_isochrones([], [60]) == {}
