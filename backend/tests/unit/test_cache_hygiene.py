"""缓存维护操作：独立连接 + 超限裁剪真的能缩体积。"""

from __future__ import annotations

import time
from pathlib import Path

from app.repos.cache_repo import CacheRepo


def test_enforce_size_limit_shrinks_db(tmp_path: Path):
    """超限时按最久未用删 od_cache，并靠 VACUUM + checkpoint 真的把文件缩下来。

    顺序错了会「越删越大，一路删到空表」；这条测试直接量磁盘上的文件大小。
    """
    cache = CacheRepo(tmp_path / "big.db")
    big_payload = ["x" * 4096] * 2
    for i in range(220):
        cache.put_od(f"F{i:03d}", f"T{i:03d}", "2026-12-21", big_payload)
    before_mb = cache.db_size_mb()
    before_n = cache.od_count()
    assert before_mb > 0.5 and before_n == 220

    deleted = cache.enforce_size_limit(max_mb=0.05, batch=40)
    assert deleted > 0, "超过上限应实际删掉记录"
    assert cache.od_count() < before_n
    assert cache.db_size_mb() < before_mb, "VACUUM/checkpoint 必须让文件真的变小"
    # 主连接没有被维护操作改坏：还能正常读写
    cache.put_od("NEW", "DST", "2026-12-21", ["ok"])
    assert cache.get_od("NEW", "DST", "2026-12-21") is not None
    cache.close()


def test_import_snapshot_does_not_touch_main_connection(tmp_path: Path):
    """import_snapshot 用独立连接，主连接事务状态（isolation_level）不被改动。"""
    src = CacheRepo(tmp_path / "src.db")
    src.put_od("AAA", "BBB", "2026-12-21", ["row"])
    src.export_snapshot(tmp_path / "snap.db", slim=False)
    src.close()

    dst = CacheRepo(tmp_path / "dst.db")
    level_before = dst._conn.isolation_level
    moved = dst.import_snapshot(tmp_path / "snap.db")
    assert moved == 1
    assert dst._conn.isolation_level == level_before, "维护操作不应修改主连接隔离级别"
    got = dst.get_od("AAA", "BBB", "2026-12-21")
    assert got and got[0] == ["row"]
    # 重复导入被压缩标记挡住
    assert dst.import_snapshot(tmp_path / "snap.db") == 0
    dst.close()


def test_od_rows_from_prefers_non_empty_nearest(tmp_path: Path):
    cache = CacheRepo(tmp_path / "od.db")
    cache.put_od("AAA", "BBB", "2026-12-21", [])
    cache.put_od("AAA", "BBB", "2026-12-18", ["train"])
    cache.put_od("AAA", "CCC", "2026-12-21", ["train2"])
    cache.put_od("ZZZ", "BBB", "2026-12-21", ["other-from"])

    rows = cache.od_rows_from(["AAA"], "2026-12-21", 7)
    by_to = {r[1]: r for r in rows}
    assert set(by_to) == {"BBB", "CCC"}, "只取指定出发站、跳过空响应、跨站不混"
    assert by_to["BBB"][2] == ["train"] and by_to["BBB"][3] == "2026-12-18"
    assert cache.od_rows_from(["AAA"], "2026-12-21", 0) == []
    cache.close()


def test_cache_repo_init_does_not_need_write_lock_when_schema_ready(tmp_path: Path):
    """已初始化的库在后台抓取任务持写锁时也必须能秒开（v0.6.3 桌面端打不开事故）。

    旧实现在构造时无条件 PRAGMA/建表/写 schema_version，抓取进程正在写库时会
    等满 15 秒 busy timeout 甚至启动失败；现在已有库初始化阶段零写事务、只读。
    """
    import sqlite3
    import time

    path = tmp_path / "ready.db"
    first = CacheRepo(path)
    first.close()

    locker = sqlite3.connect(str(path), timeout=0.1)
    locker.execute("BEGIN IMMEDIATE")
    try:
        started = time.time()
        second = CacheRepo(path)
        elapsed = time.time() - started
        assert elapsed < 0.5, f"持写锁时初始化不应阻塞，实际 {elapsed:.2f}s"
        assert second.od_count() == 0
        second.close()
    finally:
        locker.rollback()
        locker.close()


def test_enforce_size_limit_stops_when_size_cannot_shrink(tmp_path: Path, monkeypatch):
    """删了但文件体积没降（checkpoint busy）必须立刻停，绝不能继续循环删空 OD。"""
    cache = CacheRepo(tmp_path / "stuck.db")
    for i in range(100):
        cache.put_od(f"F{i:03d}", "T", "2026-12-21", ["x" * 2048])
    monkeypatch.setattr(cache, "_main_size_mb", lambda: 999.0)
    deleted = cache.enforce_size_limit(max_mb=1, batch=10)
    assert deleted == 10, f"体积不降时只能试一批就停，实际删了 {deleted}"
    assert cache.od_count() == 90
    cache.close()
