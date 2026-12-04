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
