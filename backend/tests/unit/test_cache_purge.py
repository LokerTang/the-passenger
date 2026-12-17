"""缓存清理的回归：确保体积封顶按 LRU 淘汰旧数据、且不误删新数据/快照。"""
from __future__ import annotations

import time
from pathlib import Path

from app.repos.cache_repo import CacheRepo


def _fill(repo: CacheRepo, n_old: int, n_new: int) -> int:
    now = int(time.time())
    with repo._lock, repo._conn:
        for i in range(n_old):
            repo._conn.execute(
                "INSERT INTO od_cache VALUES (?,?,?,?,?)",
                (f"OLD{i}", "B", "2026-12-08", '{"x":1}' * 50, now - 90 * 86400),
            )
        for i in range(n_new):
            repo._conn.execute(
                "INSERT INTO od_cache VALUES (?,?,?,?,?)",
                (f"NEW{i}", "B", "2026-12-08", '{"x":1}' * 50, now),
            )
    repo._truncate_wal()
    return now


def test_purge_expired_keeps_od_cache(tmp_path: Path):
    """过期清理只清派生结果缓存，不碰昂贵的 OD 原始响应。"""
    repo = CacheRepo(tmp_path / "t.db")
    now = _fill(repo, 10, 0)
    with repo._lock, repo._conn:
        repo._conn.execute(
            "INSERT INTO reach_cache VALUES ('old', '{}', ?)", (now - 90 * 86400,)
        )
        repo._conn.execute(
            "INSERT INTO reach_cache VALUES ('fresh', '{}', ?)", (now - 86400,)
        )
    repo.purge_expired(keep_days=14)
    assert repo._conn.execute("SELECT count(*) FROM od_cache").fetchone()[0] == 10
    left = {r[0] for r in repo._conn.execute("SELECT cache_key FROM reach_cache").fetchall()}
    assert left == {"fresh"}, f"应只清过期的派生结果，实际留下 {left}"
    repo.close()


def test_enforce_size_limit_drops_oldest_first(tmp_path: Path):
    """体积封顶应只淘汰最旧的，新数据必须留下。"""
    repo = CacheRepo(tmp_path / "t.db")
    now = _fill(repo, 500, 500)
    repo.enforce_size_limit(max_mb=0.40)
    new_left = repo._conn.execute(
        "SELECT count(*) FROM od_cache WHERE fetched_at >= ?", (now - 60,)
    ).fetchone()[0]
    old_left = repo._conn.execute(
        "SELECT count(*) FROM od_cache WHERE fetched_at < ?", (now - 60,)
    ).fetchone()[0]
    assert new_left == 500, "新数据被误删"
    assert old_left < 500, "旧数据未被优先淘汰"
    repo.close()


def test_enforce_size_limit_noop_when_small(tmp_path: Path):
    repo = CacheRepo(tmp_path / "t.db")
    _fill(repo, 10, 10)
    assert repo.enforce_size_limit(max_mb=1000) == 0
    assert repo._conn.execute("SELECT count(*) FROM od_cache").fetchone()[0] == 20
    repo.close()
