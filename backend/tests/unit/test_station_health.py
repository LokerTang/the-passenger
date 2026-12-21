"""station_hsr 体检：有证据的误标翻正、无证据负标记删除、有证据的负标记保留。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from app.repos.cache_repo import CacheRepo
from app.services.station_health import fix_station_hsr


def _raw_row(code: str, frm: str, to: str) -> str:
    f = [""] * 59
    f[0] = "S" * 64
    f[2] = f"{code}-01"
    f[3] = code
    f[6] = frm
    f[7] = to
    f[8] = "08:00"
    f[9] = "09:00"
    f[10] = "01:00"
    f[39] = "O007450000"
    return "|".join(f)


def _seed(cache: CacheRepo) -> None:
    # MIS：被标无高铁，但库里确实有该站自身的 G 车次 → 应翻正
    cache.put_od("MIS", "DST", "2026-12-07", [_raw_row("G1", "MIS", "DST")])
    # BAD：只由空响应得出负标记 → 应删除
    cache.put_od("BAD", "DST", "2026-12-07", [])
    # SPEED：有非空响应但只有普速 V（2026 版编号，原 K 字头），且该站不在高字头到达站里 → 有证据，保留
    cache.put_od("SPEED", "DST", "2026-12-07", [_raw_row("V2", "SPEED", "DST")])
    cache.mark_hsr(["MIS", "BAD", "SPEED"], False)


def test_audit_flips_removes_and_keeps(tmp_path: Path):
    cache = CacheRepo(tmp_path / "c.db")
    _seed(cache)

    preview = cache.audit_station_hsr(apply=False)
    assert preview == {"checked": 3, "flipped": 1, "removed": 1, "kept": 1}
    assert cache.known_non_hsr() == {"MIS", "BAD", "SPEED"}, "预览不改库"

    res = cache.audit_station_hsr(apply=True)
    assert res == preview
    assert cache.known_non_hsr() == {"SPEED"}, "误标翻正、无证据删除、有证据保留"
    assert "MIS" in cache.known_hsr()
    cache.close()


def test_fix_station_hsr_works_without_row_factory(tmp_path: Path):
    """工具脚本直连 sqlite3 时没设 row_factory 也不能 AttributeError。"""
    path = tmp_path / "raw.db"
    con = sqlite3.connect(path)
    con.executescript(
        "CREATE TABLE od_cache(from_code TEXT, to_code TEXT, travel_date TEXT, payload TEXT, fetched_at INT);"
        "CREATE TABLE station_hsr(code TEXT PRIMARY KEY, has_hsr INT, updated_at INT);"
        "INSERT INTO station_hsr VALUES('MIS',0,1);"
    )
    con.commit()
    con.close()
    CacheRepo(path).close()  # 补全其余表
    con = sqlite3.connect(path)
    con.execute(
        "INSERT INTO od_cache VALUES('MIS','DST','2026-12-07',?,1)",
        (f'["{_raw_row("G1", "MIS", "DST")}"]',),
    )
    con.commit()
    res = fix_station_hsr(con, apply=True)
    assert res["flipped"] == 1
    assert con.execute("SELECT has_hsr FROM station_hsr WHERE code='MIS'").fetchone()[0] == 1
    con.close()
