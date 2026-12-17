"""把 city_rep（目的地代表站记忆）对齐到「od_cache 里实际用过的 to_code」。

为什么要单独做：
    city_rep 存的是**目的地**代表站，判断依据应该是 od_cache 里该城各站
    作为 to_code 出现多少次。用出发侧的 from_code 统计去写是错的
    （那样得到的是「这座城市发了多少车」，不是「我们用什么站名去查它」）。

    一旦记忆漂到没有数据的站，`_build_pairs` 会按它生成键，
    而 od_cache 里存的是别的站，缓存全部对不上——看起来像「数据没了」。

用法：
    python tools/fix_city_rep.py --db backend/data/snapshot.db
    python tools/fix_city_rep.py --db backend/data/snapshot.db --apply
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.script_settings import script_settings  # noqa: E402
from app.repos.station_repo import get_station_repo  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    repo = get_station_repo(script_settings().data_dir)
    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row

    # 统计每个站作为「目的地」被查过多少次
    hits: Counter[str] = Counter()
    for r in con.execute("SELECT to_code, COUNT(*) AS n FROM od_cache GROUP BY to_code"):
        hits[r["to_code"]] = r["n"]

    by_city: dict[str, Counter[str]] = defaultdict(Counter)
    for code, n in hits.items():
        st = repo.get(code)
        if st is not None:
            by_city[st.city_norm][code] += n

    current = {r["city"]: r["code"] for r in con.execute("SELECT city, code FROM city_rep")}

    def hub_score(st) -> int:
        """名字越像主站分越低：城市+方位 → 城市名 → 城市名前缀 → 其它。"""
        for i, d in enumerate("北南东西"):
            if st.name == f"{st.city_norm}{d}":
                return i
        if st.name == st.city_norm:
            return 4
        if len(st.name) >= 2 and (st.name.startswith(st.city_norm) or st.city_norm.startswith(st.name)):
            return 4
        return 9

    fixed = 0
    for city_norm, counter in sorted(by_city.items(), key=lambda x: -sum(x[1].values())):
        cur = current.get(city_norm)
        # 现有记忆还有数据就保留（键已经绑定，换掉等于作废）
        if cur and counter.get(cur, 0) > 0:
            continue
        # 记忆缺失或指向的站没数据：从「真正查过 且 名字像主站」的站里挑。
        # 必须排除乡镇站 —— 张掖的平原堡、酒泉的金塔都被查过，
        # 但它们只是路过的中间站，拿它们当城市代表站，整个方向会被判成不可达。
        ranked = sorted(
            (
                (hub_score(st), -n, code)
                for code, n in counter.items()
                if (st := repo.get(code)) is not None and hub_score(st) <= 4
            )
        )
        if not ranked:
            continue
        best, n = ranked[0][2], counter[ranked[0][2]]
        best_name = repo.get(best).name if repo.get(best) else best
        cur_name = (repo.get(cur).name if cur and repo.get(cur) else cur) or "(无)"
        print(f"  {city_norm}: {cur_name} → {best_name}（{n} 次）")
        fixed += 1
        if args.apply:
            con.execute(
                "INSERT OR REPLACE INTO city_rep(city, code, updated_at) VALUES(?,?,?)",
                (city_norm, best, int(time.time())),
            )

    print(f"\n{'已修正' if args.apply else '待修正'} {fixed} 个城市")
    if args.apply:
        con.commit()
    else:
        print("加 --apply 才会写库")
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
