"""把 od_cache 的记录从「旧代表站」迁到「新代表站」键下。

背景：
    旧版按站名启发式选代表站，石家庄用了石家庄北、济南用了济南东、上海用了上海南。
    12306 会把出发站扩展成整座城市，所以那些记录的 **payload 是全城车次**
    （实测：石家庄北→安阳东 46 趟高铁，其中 37 趟的出发站是石家庄站）。

    换句话说数据本身是完整的，只是键落在错站上。新逻辑选主站后，
    `get_od_nearby` 按 from_code 精确匹配、不跨站，这 1200 多条记录就全部查不到了 ——
    重采要为此白烧 1600 次请求。

    这里把 payload 原样复制到新键下，让重算直接命中缓存，不联网。

用法：
    python tools/migrate_od_keys.py --db backend/data/snapshot.db            # 预演
    python tools/migrate_od_keys.py --db backend/data/snapshot.db --apply    # 落库
"""

from __future__ import annotations

import argparse
import datetime
import json
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.script_settings import script_settings  # noqa: E402
from app.crawler.parser import parse_result  # noqa: E402
from app.repos.cache_repo import PROBE_VER  # noqa: E402
from app.repos.station_repo import get_station_repo  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--apply", action="store_true", help="不带此参数只预演，不写库")
    args = ap.parse_args()

    db = Path(args.db)
    if not db.exists():
        print(f"找不到数据库：{db}")
        return 1

    repo = get_station_repo(script_settings().data_dir)
    con = sqlite3.connect(str(db))
    con.row_factory = sqlite3.Row

    # 老库的 probe_cache 还没有口径版本列，补上（已有记录默认 0 = 旧口径）
    if "probe_ver" not in {r[1] for r in con.execute("PRAGMA table_info(probe_cache)")}:
        con.execute("ALTER TABLE probe_cache ADD COLUMN probe_ver INTEGER NOT NULL DEFAULT 0")
        con.commit()
        print("已给 probe_cache 补上 probe_ver 列")

    rows = con.execute(
        "SELECT from_code, to_code, travel_date, payload, fetched_at FROM od_cache"
    ).fetchall()
    print(f"{db.name}：od_cache {len(rows)} 条")

    by_city: dict[str, list[sqlite3.Row]] = defaultdict(list)
    unknown = 0
    for r in rows:
        st = repo.get(r["from_code"])
        if st is None:
            unknown += 1
            continue
        by_city[st.city_norm].append(r)
    if unknown:
        print(f"  跳过 {unknown} 条：出发站不在站库里")

    total_add = 0
    changed = 0
    for city_norm, recs in sorted(by_city.items(), key=lambda x: -len(x[1])):
        # 从 payload 统计「全城各站发车量」—— 离线版 _pick_origin_stations
        share: Counter[str] = Counter()
        parsed_cache: dict[str, list] = {}
        for r in recs:
            key = r["payload"]
            trains = parsed_cache.get(key)
            if trains is None:
                try:
                    trains = parse_result(json.loads(key))
                except Exception:  # noqa: BLE001 个别坏数据不影响整体
                    trains = []
                parsed_cache[key] = trains
            for t in trains:
                if t.is_hsr:
                    share[t.from_code] += 1

        cur_codes = {r["from_code"] for r in recs}
        if not share:
            print(f"  {city_norm}: {len(recs)} 条，payload 里没有高铁车次，跳过")
            continue
        # 只在本城市的站里选，避免 12306 把邻市车站混进来
        local = {code: n for code, n in share.items() if (s := repo.get(code)) and s.city_norm == city_norm}
        if not local:
            print(f"  {city_norm}: 统计到的发车站都不属于本市，跳过")
            continue
        best_code = max(local, key=lambda c: local[c])
        best = repo.get(best_code)
        assert best is not None

        if cur_codes == {best_code}:
            print(f"  {city_norm}: 已经只用 {best.name}（{local[best_code]} 趟），无需迁移 [{len(recs)} 条]")
            continue

        moving = sorted(cur_codes - {best_code})
        cur_names = "/".join((repo.get(c).name if repo.get(c) else c) for c in moving)
        # 已经有新键的记录（可能来自后来的正常查询）就不覆盖，保留较新的那份
        existing_keys = {
            (r["to_code"], r["travel_date"])
            for r in con.execute(
                "SELECT to_code, travel_date FROM od_cache WHERE from_code=?", (best_code,)
            )
        }
        to_add = [r for r in recs if (r["to_code"], r["travel_date"]) not in existing_keys]

        print(
            f"  {city_norm}: {cur_names} → {best.name}（{local[best_code]} 趟）"
            f"  可迁 {len(to_add)}/{len(recs)} 条"
        )
        changed += 1
        total_add += len(to_add)

        if args.apply:
            # 把「离线统计出的全城发车量」写进 probe_cache：
            # _pick_origin_stations 下次会直接命中缓存选中同一个站，
            # 否则它走 3 个枢纽的探测，可能选出另一个站 —— 迁移的键又对不上了。
            today = datetime.date.today().isoformat()
            con.executemany(
                "INSERT OR REPLACE INTO probe_cache(code,travel_date,has_hsr,probe_ver,updated_at)"
                " VALUES(?,?,?,?,?)",
                [(code, today, n, PROBE_VER, int(time.time())) for code, n in local.items()],
            )
            # 注意：这里不要写 city_rep。它存的是**目的地**代表站，
            # 该用 to_code 统计（见 fix_city_rep.py）；用出发侧的 from_code 去写，
            # 会把记忆改成错站，整批缓存键跟着失效。
            if to_add:
                con.executemany(
                    "INSERT OR IGNORE INTO od_cache(from_code,to_code,travel_date,payload,fetched_at)"
                    " VALUES(?,?,?,?,?)",
                    [
                        (best_code, r["to_code"], r["travel_date"], r["payload"], r["fetched_at"])
                        for r in to_add
                    ],
                )
            con.commit()

    print(f"\n{'已写入' if args.apply else '预演'}：{changed} 个城市，新增 {total_add} 条")
    if not args.apply:
        print("加 --apply 才会真正写库")
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
