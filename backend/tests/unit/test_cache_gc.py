"""按代清理旧缓存（不按日期）：只有同组出现更新数据才删旧代，老数据没更新永不删。"""
from __future__ import annotations

import json
import time
from pathlib import Path

from app.repos.cache_repo import CacheRepo


def _put_od(repo: CacheRepo, frm: str, to: str, date: str, fetched_at: int, payload='["x"]') -> None:
    with repo._lock, repo._conn:
        repo._conn.execute(
            "INSERT OR REPLACE INTO od_cache VALUES (?,?,?,?,?)",
            (frm, to, date, payload, fetched_at),
        )


def _put_reach(repo: CacheRepo, key: str, created_at: int, body: str = "{}") -> None:
    with repo._lock, repo._conn:
        repo._conn.execute(
            "INSERT OR REPLACE INTO reach_cache VALUES (?,?,?)", (key, body, created_at)
        )


def _od_rows(repo: CacheRepo) -> set[tuple[str, str, str, int]]:
    return {
        (r["from_code"], r["to_code"], r["travel_date"], r["fetched_at"])
        for r in repo._conn.execute("SELECT * FROM od_cache").fetchall()
    }


def test_od_only_deletes_older_generation_when_newer_exists(tmp_path: Path):
    repo = CacheRepo(tmp_path / "gc.db")
    # A 线路：两代（旧代两个日期，新代一个日期）→ 只删旧代两行
    _put_od(repo, "A", "B", "2026-01-01", 100)
    _put_od(repo, "A", "B", "2026-01-02", 100)
    _put_od(repo, "A", "B", "2026-12-31", 500)
    # B 线路：只有一代，而且 fetched_at 是 2020 年（无论多老都不删）
    _put_od(repo, "B", "C", "2020-01-01", 1)
    res = repo.gc_old_generations(od_keep=1, reach_keep=1, dry_run=False)
    assert res["od_deleted"] == 2
    assert _od_rows(repo) == {
        ("A", "B", "2026-12-31", 500),
        ("B", "C", "2020-01-01", 1),
    }
    assert res["od_remaining"] == 2
    # 幂等
    again = repo.gc_old_generations(od_keep=1, reach_keep=1, dry_run=False)
    assert again["od_deleted"] == 0 and again["reach_deleted"] == 0
    repo.close()


def test_od_same_timestamp_rows_are_one_generation(tmp_path: Path):
    """同一代的多行（同 fetched_at、不同日期）必须整代保留，不能被 ROW_NUMBER 误删。"""
    repo = CacheRepo(tmp_path / "gc.db")
    _put_od(repo, "A", "B", "2026-12-30", 500)
    _put_od(repo, "A", "B", "2026-12-31", 500)
    _put_od(repo, "A", "B", "2026-12-29", 100)
    res = repo.gc_old_generations(od_keep=1, reach_keep=0, dry_run=False)
    assert res["od_deleted"] == 1
    assert _od_rows(repo) == {
        ("A", "B", "2026-12-30", 500),
        ("A", "B", "2026-12-31", 500),
    }
    repo.close()


def test_od_keep_two_generations(tmp_path: Path):
    repo = CacheRepo(tmp_path / "gc.db")
    _put_od(repo, "A", "B", "d1", 100)
    _put_od(repo, "A", "B", "d2", 200)
    _put_od(repo, "A", "B", "d3", 300)
    res = repo.gc_old_generations(od_keep=2, reach_keep=0, dry_run=False)
    assert res["od_deleted"] == 1
    assert _od_rows(repo) == {("A", "B", "d2", 200), ("A", "B", "d3", 300)}
    repo.close()


def test_dry_run_and_disable_switches(tmp_path: Path):
    repo = CacheRepo(tmp_path / "gc.db")
    _put_od(repo, "A", "B", "d1", 100)
    _put_od(repo, "A", "B", "d2", 200)
    dry = repo.gc_old_generations(od_keep=1, reach_keep=1, dry_run=True)
    assert dry["od_deleted"] == 1 and dry["dry_run"] is True
    assert repo.od_count() == 2, "dry-run 不能删数据"
    assert repo.get_meta("gc_last_at") == "", "dry-run 不应写清理记录"
    off = repo.gc_old_generations(od_keep=0, reach_keep=0, dry_run=False)
    assert off["od_deleted"] == 0 and repo.od_count() == 2
    repo.close()


def test_reach_keeps_latest_generation_per_dimension(tmp_path: Path):
    repo = CacheRepo(tmp_path / "gc.db")
    # 同一维度（v19|深圳|SZQ|180|XGTKDC）两个日期结果 → 留最新 created_at
    _put_reach(repo, "v19|深圳|SZQ|180|2026-12-30|XGTKDC", 100)
    _put_reach(repo, "v19|深圳|SZQ|180|2026-12-31|XGTKDC", 200)
    # 另一维度（不同档位）没更新过：旧数据也保留
    _put_reach(repo, "v19|深圳|SZQ|240|2020-01-01|XGTKDC", 1)
    # 同时间戳多行属于同一代：都保留
    _put_reach(repo, "v19|广州|GZQ|180|2026-12-30|XGTKDC", 300)
    _put_reach(repo, "v19|广州|GZQ|180|2026-12-31|XGTKDC", 300)
    # 旧版本/畸形键不碰
    _put_reach(repo, "v18|深圳|SZQ|180|2026-01-01|XGTKDC", 100)
    _put_reach(repo, "legacy-key", 1)
    res = repo.gc_old_generations(od_keep=0, reach_keep=1, dry_run=False)
    assert res["reach_deleted"] == 1
    keys = {r[0] for r in repo._conn.execute("SELECT cache_key FROM reach_cache").fetchall()}
    assert keys == {
        "v19|深圳|SZQ|180|2026-12-31|XGTKDC",
        "v19|深圳|SZQ|240|2020-01-01|XGTKDC",
        "v19|广州|GZQ|180|2026-12-30|XGTKDC",
        "v19|广州|GZQ|180|2026-12-31|XGTKDC",
        "v18|深圳|SZQ|180|2026-01-01|XGTKDC",
        "legacy-key",
    }
    repo.close()


def test_gc_writes_meta_result(tmp_path: Path):
    repo = CacheRepo(tmp_path / "gc.db")
    _put_od(repo, "A", "B", "d1", 100)
    _put_od(repo, "A", "B", "d2", 200)
    repo.gc_old_generations(od_keep=1, reach_keep=1, dry_run=False)
    assert repo.get_meta("gc_last_at") != ""
    saved = json.loads(repo.get_meta("gc_last_result"))
    assert saved["od_deleted"] == 1 and saved["dry_run"] is False
    repo.close()


def test_gc_handles_locked_db_without_raising(tmp_path: Path):
    """并发写库抢不到锁时只能报 locked，不能抛异常、不能删错。"""
    import sqlite3

    repo = CacheRepo(tmp_path / "gc.db")
    _put_od(repo, "A", "B", "d1", 100)
    _put_od(repo, "A", "B", "d2", 200)
    locker = sqlite3.connect(str(tmp_path / "gc.db"), timeout=0.1)
    locker.execute("BEGIN IMMEDIATE")
    try:
        res = repo.gc_old_generations(od_keep=1, reach_keep=1, dry_run=False)
        assert res["locked"] is True
        assert res["od_deleted"] == 0  # 没删到或跳过，不抛异常
        assert repo.od_count() == 2
    finally:
        locker.rollback()
        locker.close()
    # 锁释放后下次续跑成功
    ok = repo.gc_old_generations(od_keep=1, reach_keep=1, dry_run=False)
    assert ok["od_deleted"] == 1
    repo.close()
