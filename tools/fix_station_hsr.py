"""体检并纠正 station_hsr 的错误标记。

两类错误：

1. 误标为「无高铁」（has_hsr=0），但该站自身确有 G/D/C 停靠。
   原因：12306 会把到达站扩展成整座城市，查 A 站返回的可能全是 B 站的车次，
   A 没出现在结果里只说明它不是实际到达站。
   判据（严格）：od_cache 里出现 **该站自己**（from_code 或 to_code）的 G/D/C 车次。

2. 负标记毫无证据：只由「空响应」得出。某条 OD 没有直达车，不代表这座城市
   没有高铁 —— 实测这会把安顺西标黑，代表站退化到从未抓过的关岭，
   整座城市静默归零。这类标记直接删掉，让它回到「未知」。

用法：
    python tools/fix_station_hsr.py --db backend/data/snapshot.db
    python tools/fix_station_hsr.py --db backend/data/snapshot.db --apply
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.crawler.parser import parse_result  # noqa: E402


def classify(con: sqlite3.Connection, code: str) -> tuple[str, bool]:
    """返回 (结论, 是否见过非空响应)。结论：hsr / negative / unproven。"""
    rows = con.execute(
        "SELECT payload FROM od_cache WHERE to_code=? OR from_code=? LIMIT 8", (code, code)
    ).fetchall()
    if not rows:
        return "unproven", False
    nonempty = False
    for r in rows:
        try:
            trains = parse_result(json.loads(r["payload"]))
        except Exception:  # noqa: BLE001 坏数据跳过
            continue
        if trains:
            nonempty = True
        if any(t.is_hsr and (t.to_code == code or t.from_code == code) for t in trains):
            return "hsr", True
    return ("negative" if nonempty else "unproven"), nonempty


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row

    zeros = [r["code"] for r in con.execute("SELECT code FROM station_hsr WHERE has_hsr=0")]
    print(f"{Path(args.db).name}：has_hsr=0 共 {len(zeros)} 条")

    flip: list[str] = []
    unproven: list[str] = []
    kept = 0
    for code in zeros:
        verdict, _ = classify(con, code)
        if verdict == "hsr":
            flip.append(code)
        elif verdict == "unproven":
            unproven.append(code)
        else:
            kept += 1

    print(f"  误标（该站自身确有高铁）：{len(flip)} 条 → 改为 1")
    print(f"  无证据（只由空响应得出）：{len(unproven)} 条 → 删除")
    print(f"  有证据的负标记：{kept} 条 → 保留")

    if args.apply:
        if flip:
            con.executemany("UPDATE station_hsr SET has_hsr=1 WHERE code=?", [(c,) for c in flip])
        if unproven:
            con.executemany("DELETE FROM station_hsr WHERE code=?", [(c,) for c in unproven])
        con.commit()
        print("已写库")
    else:
        print("加 --apply 才会写库")
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
