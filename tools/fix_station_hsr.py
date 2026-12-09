"""纠正 station_hsr 的误标：把「该站自身确有高铁」的 has_hsr=0 改回 1。

为什么会有误标：
    `_fetch_all` 曾按单站判断「本次查询没在这一站落地 = 这一站没高铁」。
    但 12306 会把到达站扩展成整座城市 —— 查 A 站返回的可能全是 B 站的车次，
    A 没出现在结果里只说明它不是实际到达站，不代表它没有高铁。

    实测 827 条 has_hsr=0 里，267 条（32%）是该站自己有车却被标记的：
    邢台东、保定东、焦作西、普安县…… 这些标记会让 `_build_pairs` 换掉
    已记住的代表站，缓存键跟着漂移，前面抓的数据全部对不上。

判据（严格）：
    只有当 od_cache 里出现了 **该站自己**（from_code 或 to_code == 该站）
    的 G/D/C 车次时，才判定误标。仅"同城有车"不算 —— 那可能确实是普速站。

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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row

    zeros = [r["code"] for r in con.execute("SELECT code FROM station_hsr WHERE has_hsr=0")]
    print(f"{Path(args.db).name}：has_hsr=0 共 {len(zeros)} 条")

    wrong: list[str] = []
    for code in zeros:
        rows = con.execute(
            "SELECT payload FROM od_cache WHERE to_code=? LIMIT 2", (code,)
        ).fetchall()
        rows += con.execute(
            "SELECT payload FROM od_cache WHERE from_code=? LIMIT 2", (code,)
        ).fetchall()
        for r in rows:
            try:
                trains = parse_result(json.loads(r["payload"]))
            except Exception:  # noqa: BLE001 坏数据跳过
                continue
            if any(t.is_hsr and (t.to_code == code or t.from_code == code) for t in trains):
                wrong.append(code)
                break

    print(f"其中误标（该站自身确有高铁）：{len(wrong)} 条")
    if args.apply and wrong:
        con.executemany(
            "UPDATE station_hsr SET has_hsr=1 WHERE code=?", [(c,) for c in wrong]
        )
        con.commit()
        print("已纠正")
    elif not args.apply:
        print("加 --apply 才会写库")
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
