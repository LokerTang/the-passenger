"""从本地缓存抽取多城真实响应，生成解析回归 fixture。

12306 一旦改字段，`parse_result` 会最先亮红灯。但原有 fixture 只有一份，
覆盖不到不同城市/车种/字段组合。这个脚本把本地缓存里散落的多城真实响应
抽样沉淀成 fixture，让回归测试有更宽的覆盖面。

只能在本机有缓存时跑（离线可运行），产出提交进仓库后 CI 才有意义。

用法：
  python backend/scripts/gen_parse_fixtures.py                # 默认 10 城 × 2 对 × 10 条
  python backend/scripts/gen_parse_fixtures.py --cities 15 --pairs 3 --items 12
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.crawler.parser import parse_result  # noqa: E402
from app.repos.station_repo import get_station_repo  # noqa: E402
from app.core.script_settings import script_settings  # noqa: E402

OUT = BACKEND / "tests" / "fixtures" / "multicity"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cities", type=int, default=10, help="抽多少座出发城市")
    ap.add_argument("--pairs", type=int, default=2, help="每城抽多少对 OD")
    ap.add_argument("--items", type=int, default=10, help="每对保留多少条原始行")
    args = ap.parse_args()

    settings = script_settings()
    repo = get_station_repo(settings.data_dir)
    db = Path(settings.db_path)
    if not db.exists():
        print(f"本地库不存在：{db}")
        return 1

    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT from_code, to_code, travel_date, payload FROM od_cache "
            "WHERE length(payload) > 200 ORDER BY fetched_at DESC LIMIT 4000"
        ).fetchall()
    finally:
        con.close()

    # 按出发城市聚合，每城最多留 pairs 对；只保留真能解析出车次的样本
    by_city: dict[str, list[dict]] = {}
    for from_code, to_code, date, payload in rows:
        st = repo.get(from_code)
        if st is None:
            continue
        city = st.city
        bucket = by_city.setdefault(city, [])
        if len(bucket) >= args.pairs:
            continue
        try:
            items = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if not isinstance(items, list) or not items:
            continue
        kept = [x for x in items if isinstance(x, str)][: args.items]
        if not kept:
            continue
        try:
            trains = parse_result(kept)
        except Exception:  # noqa: BLE001
            continue
        if not trains:
            continue
        bucket.append({"from": from_code, "to": to_code, "date": date, "items": kept})

    OUT.mkdir(parents=True, exist_ok=True)
    picked = [(c, v) for c, v in by_city.items() if v][: args.cities]
    total_items = 0
    for city, pairs in picked:
        doc = {"city": city, "pairs": pairs}
        safe = city.replace("/", "_")
        (OUT / f"{safe}.json").write_text(
            json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        n = sum(len(p["items"]) for p in pairs)
        total_items += n
        print(f"✔ {city}：{len(pairs)} 对 / {n} 条原始行")

    size = sum(f.stat().st_size for f in OUT.glob("*.json")) / 1024
    print(f"\n完成：{len(picked)} 城 / {total_items} 条 / {size:.0f} KB → {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
