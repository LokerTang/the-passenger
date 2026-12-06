"""等时圈（真实可达区域）计算 —— 纯 Python，无第三方依赖。

为什么用「网格化包络」而不是凸包或插值：
  * 凸包会把海岸、山区的缺口也圈进去，画出来像块大饼，是"假圈"
  * 空间插值会把"没站的地方"脑补出等时线，更假
  * 网格化只把"离真实可达车站足够近"的格子算作可达，再取这些格子的外轮廓 ——
    圈跟着车站走，没站的地方自然凹进去，最接近真实

轮廓提取用「格子并集边界」：每个填充格子贡献四条边，相邻格子共享的边成对抵消，
剩下的就是外轮廓。比 marching squares 更稳——没有鞍点歧义、不会切出碎片。
"""

from __future__ import annotations

import math

# 网格 0.06°（≈6.5km），缓冲 0.24°（≈26km）：车站周边约半小时公共交通/接驳的范围，
# 邻近车站的缓冲互相重叠，连成连续的"可达区域"而不是孤零零的点
DEFAULT_CELL = 0.06
DEFAULT_BUFFER = 0.24


def _dilate8(cov: list[list[int]]) -> list[list[int]]:
    """8 连通膨胀一次：把"只在对角相触"的格子用边连起来。

    不这么做的话，对角相触的填充格子会在共享角点上形成度 4 的"捏点"，
    外轮廓走到那里会打转、碎成几十片甚至死循环。
    """
    ny, nx = len(cov), len(cov[0])
    out = [row[:] for row in cov]
    for y in range(ny):
        for x in range(nx):
            if cov[y][x]:
                continue
            for yy in (y - 1, y, y + 1):
                for xx in (x - 1, x, x + 1):
                    if 0 <= yy < ny and 0 <= xx < nx and cov[yy][xx]:
                        out[y][x] = 1
                        break
                else:
                    continue
                break
    return out


def _outline(cov: list[list[int]]) -> list[list[tuple[float, float]]]:
    """对二值格子网格取并集外轮廓，返回若干闭合环（网格坐标，x=列, y=行）。"""
    ny, nx = len(cov), len(cov[0])

    edges: set[frozenset] = set()
    for y in range(ny):
        for x in range(nx):
            if not cov[y][x]:
                continue
            corners = [(x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1)]
            sides = [
                (corners[0], corners[1]),
                (corners[1], corners[3]),
                (corners[3], corners[2]),
                (corners[2], corners[0]),
            ]
            for a, b in sides:
                key = frozenset((a, b))
                if key in edges:
                    edges.remove(key)  # 两个相邻格子共享的边，抵消
                else:
                    edges.add(key)

    # 拼接成环
    adj: dict[tuple, list[tuple]] = {}
    for key in edges:
        a, b = tuple(key)
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)

    rings: list[list[tuple[float, float]]] = []
    visited: set[frozenset] = set()
    for start in adj:
        nxt = None
        for cand in adj[start]:
            if frozenset((start, cand)) not in visited:
                nxt = cand
                break
        if nxt is None:
            continue
        ring = [start]
        cur = start
        nxt_cur = nxt
        steps = 0
        while True:
            visited.add(frozenset((cur, nxt_cur)))
            ring.append(nxt_cur)
            steps += 1
            if nxt_cur == start:
                break  # 回到起点，闭合
            # 关键修复：优先选还没走过的边。度 4 的捏点处若盲目取 options[0]，
            # 会沿已走过的边来回打转，直到上限才停 —— 这才是 100% CPU
            # 空转几十分钟的真正原因（跟 Douglas-Peucker / 海岸线都无关）。
            options = [p for p in adj[nxt_cur] if p != cur]
            fresh = [p for p in options if frozenset((nxt_cur, p)) not in visited]
            # 只走没走过的边：宁可提前收环，也绝不回头踩已访问的边。
            # 12-04 的死循环就是「没新边时退回 options[0]」造成的 —— 那会沿已走过的边
            # 来回震荡，把单环成本抬到 O(顶点数)，四档叠加就是几十分钟的 CPU 空转。
            # 改为直接收环后，每条边全程最多走一次，整体严格 O(E)。
            if not fresh:
                break
            pick = fresh[0]
            cur, nxt_cur = nxt_cur, pick
            if steps > len(adj) * 4 + 16:
                break  # 防御性上限：正常环不可能超过顶点数
        if len(ring) >= 4:
            rings.append(ring)
    return rings


def _simplify(points: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    """Douglas-Peucker 简化，把格子锯齿平滑掉。"""
    if len(points) <= 2:
        return points

    def seg_dist(p, a, b):
        ax, ay = a
        bx, by = b
        px, py = p
        dx, dy = bx - ax, by - ay
        if dx == dy == 0:
            return math.hypot(px - ax, py - ay)
        t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
        return math.hypot(px - (ax + t * dx), py - (ay + t * dy))

    stack = [(0, len(points) - 1)]
    keep = {0, len(points) - 1}
    while stack:
        s, e = stack.pop()
        if e - s < 2:
            continue
        dmax, imax = 0.0, -1
        for i in range(s + 1, e):
            d = seg_dist(points[i], points[s], points[e])
            if d > dmax:
                dmax, imax = d, i
        if dmax > eps:
            keep.add(imax)
            stack.append((s, imax))
            stack.append((imax, e))
    return [points[i] for i in sorted(keep)]


def _smooth(points: list[tuple[float, float]], iterations: int = 2) -> list[tuple[float, float]]:
    """Chaikin 角切法：把折线的直角反复抹圆，让格子轮廓变成有机曲线。"""
    pts = points
    for _ in range(iterations):
        if len(pts) < 3:
            break
        out: list[tuple[float, float]] = []
        n = len(pts)
        for i in range(n):
            a = pts[i]
            b = pts[(i + 1) % n]
            out.append((0.75 * a[0] + 0.25 * b[0], 0.75 * a[1] + 0.25 * b[1]))
            out.append((0.25 * a[0] + 0.75 * b[0], 0.25 * a[1] + 0.75 * b[1]))
        pts = out
    return pts


def compute_isochrones(
    points: list[tuple[float, float, float]],
    bands: list[int],
    cell: float = DEFAULT_CELL,
    buffer: float = DEFAULT_BUFFER,
) -> dict[int, list[list[list[float]]]]:
    """points: [(lng, lat, minutes), ...]；bands: 时长档位。

    返回 {band: [ [[lng,lat], ...], ... ]}，每个 band 下是若干闭合环。
    """
    if not points:
        return {}

    lngs = [p[0] for p in points]
    lats = [p[1] for p in points]
    # 四周多留边距，避免最外圈车站的缓冲贴到网格边界、轮廓被裁断
    margin = buffer * 1.5
    minx, maxx = min(lngs) - buffer - margin, max(lngs) + buffer + margin
    miny, maxy = min(lats) - buffer - margin, max(lats) + buffer + margin

    nx = int((maxx - minx) / cell) + 3
    ny = int((maxy - miny) / cell) + 3
    INF = float("inf")

    # 1) 一次性把每个车站的"缓冲圆盘"栅格化到格子中心，记录最小分钟
    gmin = [[INF] * nx for _ in range(ny)]
    radius_cells = int(buffer / cell) + 1
    for lng, lat, mins in points:
        cx = int((lng - minx) / cell)
        cy = int((lat - miny) / cell)
        for dy in range(-radius_cells, radius_cells + 1):
            for dx in range(-radius_cells, radius_cells + 1):
                ix, iy = cx + dx, cy + dy
                if 0 <= ix < nx and 0 <= iy < ny:
                    px = minx + ix * cell
                    py = miny + iy * cell
                    if math.hypot(px - lng, py - lat) <= buffer and mins < gmin[iy][ix]:
                        gmin[iy][ix] = mins

    # 2) 每个档位取轮廓
    result: dict[int, list[list[list[float]]]] = {}
    for band in bands:
        cov = [[1 if gmin[iy][ix] <= band else 0 for ix in range(nx)] for iy in range(ny)]
        cov = _dilate8(cov)
        rings = _outline(cov)
        polys: list[list[list[float]]] = []
        for ring in rings:
            coords = [(minx + x * cell, miny + y * cell) for x, y in ring]
            coords = _simplify(coords, cell * 1.4)
            coords = _smooth(coords, 2)
            if len(coords) >= 4:
                polys.append([[round(lng, 5), round(lat, 5)] for lng, lat in coords])
        result[band] = polys

    return result
