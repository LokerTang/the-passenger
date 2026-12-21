"""体检并纠正 station_hsr 的错误标记（构建/导出时已自动体检，这里供手动单跑）。

规则见 backend/app/services/station_health.py：
  1. 该站自身在 od_cache 里确有 X/G/T/K/D/C 车次 → has_hsr 改为 1；
  2. 只由空响应得出、没有任何非空响应依据的负标记 → 删除（回到未知）；
  3. 有非空证据且确实没高铁 → 保留。

用法：
    python tools/fix_station_hsr.py --db backend/data/snapshot.db
    python tools/fix_station_hsr.py --db backend/data/snapshot.db --apply
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.station_health import fix_station_hsr  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row
    res = fix_station_hsr(con, apply=args.apply)
    print(f"{Path(args.db).name}：has_hsr=0 共 {res['checked']} 条")
    print(f"  误标（该站自身确有高铁）：{res['flipped']} 条 → 改为 1")
    print(f"  无证据（只由空响应得出）：{res['removed']} 条 → 删除")
    print(f"  有证据的负标记：{res['kept']} 条 → 保留")
    print("已写库" if args.apply else "加 --apply 才会写库")
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
