"""统计本地缓存的数据覆盖情况，用于跟踪冷启动进度。

用法：
  python backend/scripts/report_coverage.py
  python backend/scripts/report_coverage.py --markdown docs/数据覆盖.md
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import Settings  # noqa: E402
from app.repos.station_repo import get_station_repo  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--markdown", help="同时写入 Markdown 文件")
    args = ap.parse_args()

    settings = Settings()
    repo = get_station_repo(settings.data_dir)
    con = sqlite3.connect(settings.db_path)
    con.row_factory = sqlite3.Row

    rows = con.execute("SELECT from_code, to_code, travel_date, fetched_at FROM od_cache").fetchall()
    by_city: dict[str, dict] = defaultdict(lambda: {"routes": 0, "stations": set(), "dates": set(), "latest": 0})

    for r in rows:
        st = repo.get(r["from_code"])
        if st is None:
            continue
        bucket = by_city[st.city]
        bucket["routes"] += 1
        bucket["stations"].add(r["to_code"])
        bucket["dates"].add(r["travel_date"])
        bucket["latest"] = max(bucket["latest"], r["fetched_at"])

    order = sorted(by_city.items(), key=lambda kv: -kv[1]["routes"])
    total_reach = con.execute("SELECT COUNT(*) FROM reach_cache").fetchone()[0]
    size_mb = settings.db_path.stat().st_size / 1024 / 1024 if settings.db_path.exists() else 0

    lines = []
    lines.append("# 数据覆盖\n")
    lines.append(f"更新于 {time.strftime('%Y-%m-%d %H:%M')}\n")
    lines.append(f"- OD 记录：**{len(rows)}** 条，涉及 **{len(order)}** 座出发城市")
    lines.append(f"- 结果缓存：{total_reach} 条（同参数重复搜索直接命中）")
    lines.append(f"- 本地库大小：{size_mb:.1f} MB\n")
    lines.append("| 出发城市 | 线路数 | 覆盖到达站 | 数据日期 | 最后更新 |")
    lines.append("|---|---|---|---|---|")
    for city, b in order:
        dates = sorted(b["dates"])
        span = dates[0] if len(dates) == 1 else f"{dates[0]} ~ {dates[-1]}"
        updated = time.strftime("%m-%d %H:%M", time.localtime(b["latest"]))
        lines.append(f"| {city} | {b['routes']} | {len(b['stations'])} | {span} | {updated} |")

    text = "\n".join(lines)
    print(text)
    if args.markdown:
        Path(args.markdown).write_text(text + "\n", encoding="utf-8")
        print(f"\n已写入 {args.markdown}")


if __name__ == "__main__":
    main()
