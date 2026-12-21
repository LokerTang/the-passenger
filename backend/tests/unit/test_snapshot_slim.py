"""快照导出/导入的体积与合并语义。

快照随安装包分发，是"新机器一装就有数据"的基础。它有两个容易被改坏的约束：

  1. **瘦身不能丢线路**：Gitee 单附件上限 100MB，`export_snapshot(slim=True)`
     删结果缓存、每对线路只留最新一天。删多一行就意味着一条线路永久缺失；
  2. **导入不能覆盖本地新数据**：快照里的 `fetched_at` 是打包时的旧时间，
     合并时本地版本必须优先，否则用户自己刚抓的数据会被旧快照顶掉。
"""

from __future__ import annotations

from pathlib import Path

from app.repos.cache_repo import CacheRepo


def _seed(cache: CacheRepo) -> None:
    cache.put_od("IOQ", "IZQ", "2026-12-01", ["v1"])
    cache.put_od("IOQ", "IZQ", "2026-12-05", ["v2"])  # 同线路的更新一天
    cache.put_od("IOQ", "TLU", "2026-12-03", ["v3"])
    cache.put_od("KQW", "ASE", "2026-12-02", [])  # 空响应也是一条有效线路
    cache.put_reach("v17|测试市|ABC|180|2026-12-01|GDC", {"points": []})


def _pairs(cache: CacheRepo) -> set[tuple[str, str]]:
    rows = cache._conn.execute("SELECT DISTINCT from_code, to_code FROM od_cache").fetchall()
    return {(r[0], r[1]) for r in rows}


def test_slim_keeps_every_pair(tmp_path: Path):
    src = CacheRepo(tmp_path / "src.db")
    _seed(src)
    pairs_before = _pairs(src)
    rows_before = src.od_count()

    target = src.export_snapshot(tmp_path / "snap.db", slim=True)
    snap = CacheRepo(target)

    assert snap.od_count() <= rows_before, "瘦身只应减少行数"
    assert _pairs(snap) == pairs_before, "瘦身不能丢任何一对线路"
    assert snap.stats()["reach_cache"] == 0, "瘦身应清掉聚合结果（可本地重算）"
    snap.close()
    src.close()


def test_slim_keeps_latest_date(tmp_path: Path):
    src = CacheRepo(tmp_path / "src.db")
    _seed(src)
    target = src.export_snapshot(tmp_path / "snap.db", slim=True)
    snap = CacheRepo(target)

    hit = snap.get_od("IOQ", "IZQ", "2026-12-05")
    assert hit is not None, "应保留最新一天"
    assert snap.get_od("IOQ", "IZQ", "2026-12-01") is None, "旧日期应被裁掉"
    snap.close()
    src.close()


def test_export_without_slim_keeps_everything(tmp_path: Path):
    src = CacheRepo(tmp_path / "src.db")
    _seed(src)
    target = src.export_snapshot(tmp_path / "full.db", slim=False)
    snap = CacheRepo(target)

    assert snap.od_count() == src.od_count()
    assert snap.stats()["reach_cache"] == 1
    snap.close()
    src.close()


def test_import_does_not_overwrite_local_rows(tmp_path: Path):
    """快照里的旧数据不能顶掉本地刚抓的那份。"""
    source = CacheRepo(tmp_path / "source.db")
    source.put_od("IOQ", "IZQ", "2026-12-05", ["from-snapshot"])
    snap = tmp_path / "snap.db"
    source.export_snapshot(snap, slim=False)
    source.close()

    local = CacheRepo(tmp_path / "local.db")
    local.put_od("IOQ", "IZQ", "2026-12-05", ["from-local"])

    moved = local.import_snapshot(snap)

    assert moved == 0, "已存在的线路不计入导入数"
    payload, _ = local.get_od("IOQ", "IZQ", "2026-12-05")
    assert payload == ["from-local"], "本地数据被快照覆盖了"
    local.close()


def test_import_is_idempotent(tmp_path: Path):
    source = CacheRepo(tmp_path / "source.db")
    source.put_od("IOQ", "IZQ", "2026-12-05", ["x"])
    snap = tmp_path / "snap.db"
    source.export_snapshot(snap, slim=False)
    source.close()

    local = CacheRepo(tmp_path / "local.db")
    first = local.import_snapshot(snap)
    second = local.import_snapshot(snap)

    assert first == 1
    assert second == 0, "同一份快照不应重复导入"
    assert local.od_count() == 1
    local.close()


def test_import_missing_snapshot_is_noop(tmp_path: Path):
    local = CacheRepo(tmp_path / "local.db")
    assert local.import_snapshot(tmp_path / "nope.db") == 0
    local.close()
