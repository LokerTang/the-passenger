"""静态包体检：结构、计数、逐档单调、物理合理性，可选与后端缓存比对。

每轮抓取后跑一次：
    python tools/audit_static.py
    python tools/audit_static.py --db "%LOCALAPPDATA%/ThePassenger/passenger.db"

检查项：
  1. index.json 的城市/点数与各城市文件一致
  2. station_count == points 数；区县 station_count == stations 数；
     城市站数 == 区县之和；城市/区县的最低时长与价格能对上明细
  3. 时长档位必须单调：4 小时能到，5 小时不能消失
  4. 时长不超过档位上限、不为 0；价格不为 0/负数；站名/省份非空
  5. （可选）每个「城市×档位」与后端 reach_cache 的站点集合逐站一致
  6. 提示类：同城多站共用城市中心坐标（地图会叠点），不算错误

退出码非 0 表示存在硬错误，可直接接进 CI。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def check_city(city: str, entry: dict, doc: dict) -> list[str]:
    issues: list[str] = []
    prev: set[str] | None = None
    total = 0
    for h in entry["hours"]:
        block = doc.get(str(h))
        if block is None:
            issues.append(f"{city} {h}h: 缺档位")
            continue
        points = block.get("points") or []
        names = {p["name"] for p in points}
        total += len(points)

        if block.get("station_count") != len(points):
            issues.append(f"{city} {h}h: station_count={block.get('station_count')} != points={len(points)}")
        if len(names) != len(points):
            issues.append(f"{city} {h}h: 站名重复")

        for p in points:
            if not p.get("name") or not p.get("province"):
                issues.append(f"{city} {h}h: 站名/省份为空 {p.get('name')}")
            if not (0 < p.get("minutes", 0) <= h * 60):
                issues.append(f"{city} {h}h: 时长越界 {p.get('name')}={p.get('minutes')}")
            if p.get("price") is not None and p["price"] <= 0:
                issues.append(f"{city} {h}h: 价格非法 {p.get('name')}={p.get('price')}")

        seen: dict[tuple, int] = {}
        for g in block.get("groups") or []:
            for c in g.get("cities") or []:
                city_n = 0
                for co in c.get("counties") or []:
                    sts = co.get("stations") or []
                    key = (g.get("province"), c.get("city"), co.get("county"))
                    seen[key] = seen.get(key, 0) + len(sts)
                    city_n += co.get("station_count") or 0
                    if co.get("station_count") != len(sts):
                        issues.append(f"{city} {h}h: 区县站数 {co.get('county')}")
                    if sts:
                        if co.get("minutes") != min(s["minutes"] for s in sts):
                            issues.append(f"{city} {h}h: 区县时长 {co.get('county')}")
                        prices = [s["price"] for s in sts if s.get("price")]
                        if co.get("price") is not None and prices and co["price"] != min(prices):
                            issues.append(f"{city} {h}h: 区县价格 {co.get('county')}")
                if city_n != c.get("station_count"):
                    issues.append(f"{city} {h}h: 城市站数 {c.get('city')}")
                if c.get("counties") and c.get("minutes") != min(x["minutes"] for x in c["counties"]):
                    issues.append(f"{city} {h}h: 城市时长 {c.get('city')}")

        missing = [k for k in ((p["province"], p["city"], p["place"]) for p in points) if not seen.get(k)]
        if missing:
            issues.append(f"{city} {h}h: {len(missing)} 个点不在分组树里（示例 {missing[0]}）")

        if prev is not None and not prev <= names:
            lost = sorted(prev - names)
            issues.append(f"{city} {h}h: 比上一档少了 {len(lost)} 站 {lost[:5]}")
        prev = names

    if total != entry.get("points"):
        issues.append(f"{city}: index points={entry.get('points')} != 实际 {total}")
    return issues


def check_backend(city: str, entry: dict, db: Path) -> list[str]:
    issues: list[str] = []
    con = sqlite3.connect(db)
    try:
        for h in entry["hours"]:
            rows = con.execute(
                "SELECT result_json FROM reach_cache WHERE cache_key LIKE ? ORDER BY created_at DESC LIMIT 1",
                (f"%|{city}%|{h * 60}|%",),
            ).fetchall()
            if not rows:
                issues.append(f"{city} {h}h: 后端无对应结果")
                continue
            names = {p["name"] for p in json.loads(rows[0][0])["points"]}
            doc = _load(ROOT / "frontend" / "public" / "static-data" / f"{city}.json")
            static = {p["name"] for p in doc[str(h)]["points"]}
            if names != static:
                issues.append(f"{city} {h}h: 与后端缓存不一致 (后端 {len(names)} / 静态 {len(static)})")
    finally:
        con.close()
    return issues


def stacked_coords(entries: list[tuple[str, dict]]) -> list[str]:
    """提示：同城多站共用同一个坐标（区县/城市中心兜底），地图上会重叠。"""
    tips: list[str] = []
    for city, doc in entries:
        for h in doc:
            pts = doc[h].get("points") or []
            by_coord: dict[tuple, int] = {}
            for p in pts:
                k = (round(p["lng"], 3), round(p["lat"], 3))
                by_coord[k] = by_coord.get(k, 0) + 1
            dup = sorted((n for n in by_coord.values() if n > 1), reverse=True)
            if dup:
                tips.append(f"{city} {h}h: 最大重叠 {dup[0]} 站共用同一坐标（共 {sum(dup)} 站）")
                break
    return tips


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(ROOT / "frontend" / "public" / "static-data"))
    ap.add_argument("--db", help="可选：与后端 reach_cache 比对")
    args = ap.parse_args()

    out = Path(args.dir)
    index = _load(out / "index.json")
    issues: list[str] = []
    docs: list[tuple[str, dict]] = []

    for entry in index["cities"]:
        for key in ("province", "pinyin", "py_initials"):
            if not entry.get(key):
                issues.append(f"{entry['city']}: index 缺少 {key}（检查 pypinyin 依赖是否装齐）")
        path = out / f"{entry['city']}.json"
        if not path.exists():
            issues.append(f"{entry['city']}: 缺城市文件")
            continue
        doc = _load(path)
        docs.append((entry["city"], doc))
        issues += check_city(entry["city"], entry, doc)
        if args.db:
            issues += check_backend(entry["city"], entry, Path(args.db))

    total = sum(e["points"] for e in index["cities"])
    print(f"{len(index['cities'])} 城 / {total} 点 / {out}")
    for tip in stacked_coords(docs):
        print(f"  提示：{tip}")
    if issues:
        print(f"\n发现 {len(issues)} 个问题：")
        for msg in issues[:50]:
            print(f"  - {msg}")
        return 1
    print("未发现结构性问题")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
