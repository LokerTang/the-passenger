"""快照导入/导出的回归测试。

这里守的是一个很隐蔽的坑：SQLite 不允许在事务里 ATTACH，
失败信息是 `database snap is locked`，而它会被上层当成"导入失败但无害"吞掉。
结果就是换台电脑打开，程序正常、地图空白 —— 最难查的那种故障。
"""

from __future__ import annotations

from pathlib import Path

from app.repos.cache_repo import CacheRepo


def test_import_snapshot_into_empty_db(tmp_path: Path):
    origin = CacheRepo(tmp_path / "origin.db")
    origin.put_od("IOQ", "IZQ", "2026-12-05", ["t1", "t2"])
    origin.put_od("IOQ", "TLU", "2026-12-05", ["t3"])
    snap = tmp_path / "snapshot.db"
    origin.export_snapshot(snap)
    origin.close()

    target = CacheRepo(tmp_path / "target.db")
    moved = target.import_snapshot(snap)

    assert moved == 2, f"应导入 2 条，实际 {moved}"
    assert target.od_count() == 2
    target.close()


def test_import_snapshot_is_idempotent(tmp_path: Path):
    origin = CacheRepo(tmp_path / "o.db")
    origin.put_od("IOQ", "IZQ", "2026-12-05", ["t1"])
    snap = tmp_path / "s.db"
    origin.export_snapshot(snap)
    origin.close()

    target = CacheRepo(tmp_path / "t.db")
    assert target.import_snapshot(snap) == 1
    assert target.import_snapshot(snap) == 0, "同一份快照不应重复导入"
    assert target.od_count() == 1
    target.close()


def test_local_data_wins_over_snapshot(tmp_path: Path):
    origin = CacheRepo(tmp_path / "o.db")
    origin.put_od("IOQ", "IZQ", "2026-12-05", ["snapshot-version"])
    snap = tmp_path / "s.db"
    origin.export_snapshot(snap)
    origin.close()

    target = CacheRepo(tmp_path / "t.db")
    target.put_od("IOQ", "IZQ", "2026-12-05", ["local-version"])
    moved = target.import_snapshot(snap)

    assert moved == 0
    payload, _ = target.get_od("IOQ", "IZQ", "2026-12-05")
    assert payload == ["local-version"], "本地已有数据不应被快照覆盖"
    target.close()


def test_import_missing_snapshot(tmp_path: Path):
    target = CacheRepo(tmp_path / "t.db")
    assert target.import_snapshot(tmp_path / "nope.db") == 0
    target.close()


def test_import_snapshot_without_reach_table(tmp_path: Path):
    """老快照可能没有 reach_cache 表；不能让整份快照（连 OD）导入失败。

    reach_cache 是派生结果，缺了可以本地重算；但直接 SELECT 它会抛
    `no such table`，表现为换机后程序能开、地图空白。
    """
    import sqlite3

    snap = tmp_path / "old.db"
    con = sqlite3.connect(snap)
    try:
        con.execute(
            "CREATE TABLE od_cache (from_code TEXT, to_code TEXT, travel_date TEXT, "
            "payload TEXT, fetched_at INTEGER)"
        )
        con.execute("INSERT INTO od_cache VALUES ('IOQ','IZQ','2026-12-05','[\"t1\"]',0)")
        con.commit()
    finally:
        con.close()

    target = CacheRepo(tmp_path / "t.db")
    moved = target.import_snapshot(snap)
    assert moved == 1, "老快照的 OD 数据仍应正常导入"
    assert target.od_count() == 1
    target.close()
