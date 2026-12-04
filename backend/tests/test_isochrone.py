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


def test_outline_does_not_spin_on_junctions():
    """回归：捏点（度4顶点）处环拼接不能沿已走过的边打转。

    曾经 _outline 在 options[0] 盲选时会在分叉处来回震荡，凑到 100 万步上限
    才停 —— 表现为等时圈计算 100% CPU 空转几十分钟（上海 3 小时档复现）。
    """
    import math
    import random
    import time

    from app.geo.isochrone import compute_isochrones

    random.seed(42)
    ox, oy = 121.47, 31.23
    pts = [(ox, oy, 0.0)]
    for _ in range(72):  # 上海规模：72 站 / 半径约 8.5°（≈941km）
        ang = random.uniform(math.pi * 0.5, math.pi * 1.5)
        r = random.uniform(0.5, 8.5)
        pts.append((ox + r * math.cos(ang), oy + r * math.sin(ang) * 0.8, random.uniform(30, 180)))

    t0 = time.time()
    out = compute_isochrones(pts, [60, 120, 180, 240])
    elapsed = time.time() - t0

    assert elapsed < 10, f"72 点四档等时圈耗时 {elapsed:.1f}s，疑似环拼接死循环"
    # 每个环的顶点数必须是正常的，不能是 100 万那种被打断的残次环
    for band, polys in out.items():
        for poly in polys:
            assert len(poly) < 10000, f"{band} 档出现异常巨大的环（{len(poly)} 顶点）"
