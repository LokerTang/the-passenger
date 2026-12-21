"""统计本地缓存的数据覆盖情况，用于跟踪冷启动进度。

用法：
  python backend/scripts/report_coverage.py
  python backend/scripts/report_coverage.py --markdown docs/数据覆盖.md
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.script_settings import script_settings  # noqa: E402
from app.repos.station_repo import get_station_repo  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--markdown", help="同时写入 Markdown 文件")
    args = ap.parse_args()

    settings = script_settings()
    repo = get_station_repo(settings.data_dir)
    con = sqlite3.connect(settings.db_path)
    con.row_factory = sqlite3.Row

    rows = con.execute(
        "SELECT from_code, to_code, travel_date, fetched_at, LENGTH(payload) <= 2 AS is_empty FROM od_cache"
    ).fetchall()
    by_city: dict[str, dict] = defaultdict(lambda: {"routes": 0, "stations": set(), "dates": set(), "latest": 0, "empty": 0})
    empty_by_dest: dict[str, list[int]] = defaultdict(lambda: [0, 0])

    for r in rows:
        st = repo.get(r["from_code"])
        if st is None:
            continue
        bucket = by_city[st.city]
        bucket["routes"] += 1
        bucket["stations"].add(r["to_code"])
        bucket["dates"].add(r["travel_date"])
        bucket["latest"] = max(bucket["latest"], r["fetched_at"])
        if r["is_empty"]:
            bucket["empty"] += 1
            dst = repo.get(r["to_code"])
            if dst is not None:
                key = dst.city_norm
                empty_by_dest[key][0] += 1
                empty_by_dest[key][1] += 1
            else:
                empty_by_dest[str(r["to_code"])][0] += 1
                empty_by_dest[str(r["to_code"])][1] += 1
        else:
            dst = repo.get(r["to_code"])
            if dst is not None:
                empty_by_dest[dst.city_norm][1] += 1
            else:
                empty_by_dest[str(r["to_code"])][1] += 1

    # 另一列「导出点数」：真正出现在手机端的数据量。
    # OD 行数只是抓了多少条线路，不等于用户能看到多少东西 —— 青岛从 109 行补到
    # 164 行，导出点数 183 一个没变（补的都是 3 小时够不到的普速方向）；
    # 郑州 122 → 213 行，点数 +112。用行数排优先级会白跑一轮。
    static_points: dict[str, int] = {}
    index_path = Path(__file__).resolve().parents[2] / "frontend" / "public" / "static-data" / "index.json"
    if index_path.exists():
        try:
            for c in json.loads(index_path.read_text(encoding="utf-8")).get("cities", []):
                static_points[str(c.get("city"))] = int(c.get("points") or 0)
        except (ValueError, KeyError):
            static_points = {}

    order = sorted(by_city.items(), key=lambda kv: -kv[1]["routes"])
    total_reach = con.execute("SELECT COUNT(*) FROM reach_cache").fetchone()[0]
    size_mb = settings.db_path.stat().st_size / 1024 / 1024 if settings.db_path.exists() else 0

    lines = []
    lines.append("# 数据覆盖\n")
    lines.append(f"更新于 {time.strftime('%Y-%m-%d %H:%M')}\n")
    lines.append(f"- OD 记录：**{len(rows)}** 条，涉及 **{len(order)}** 座出发城市")
    lines.append(f"- 结果缓存：{total_reach} 条（同参数重复搜索直接命中）")
    lines.append(f"- 本地库大小：{size_mb:.1f} MB")
    if static_points:
        lines.append(
            f"- 静态包点数：**{sum(static_points.values())}**（{len(static_points)} 城；"
            "这是手机端真正能看到的站数，线路数不等于它）"
        )
    empty_total = sum(b["empty"] for b in by_city.values())
    if rows:
        lines.append(
            f"- 空响应线路：**{empty_total}** 条（{empty_total / len(rows):.1%}）——"
            " 低产方向剪枝会把它们按更长复用窗口跳过，不再每轮重抓"
        )
    lines.append("")
    lines.append("| 出发城市 | 线路数 | 覆盖到达站 | 导出点数 | 数据日期 | 最后更新 |")
    lines.append("|---|---|---|---|---|---|")
    for city, b in order:
        dates = sorted(b["dates"])
        span = dates[0] if len(dates) == 1 else f"{dates[0]} ~ {dates[-1]}"
        updated = time.strftime("%m-%d %H:%M", time.localtime(b["latest"]))
        pts = static_points.get(city.replace("市", "").replace("自治州", ""), None)
        pts_text = str(pts) if pts is not None else "—"
        lines.append(f"| {city} | {b['routes']} | {len(b['stations'])} | {pts_text} | {span} | {updated} |")

    low_yield = sorted(
        ((c, n, t) for c, (n, t) in empty_by_dest.items() if t >= 3 and n / t >= 0.8),
        key=lambda x: (-x[1] / x[2], -x[2]),
    )[:8]
    if low_yield:
        lines.append("")
        lines.append("低产方向（空响应占比 ≥80%，样本 ≥3；剪枝延长复用期，不再每轮重抓）：")
        for c, n, t in low_yield:
            lines.append(f"- {c}：{n}/{t} 条为空（{n / t:.0%}）")

    text = "\n".join(lines)
    print(text)
    if args.markdown:
        Path(args.markdown).write_text(text + "\n", encoding="utf-8")
        print(f"\n已写入 {args.markdown}")


if __name__ == "__main__":
    main()
