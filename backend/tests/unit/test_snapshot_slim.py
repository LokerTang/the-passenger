"""快照导出/导入的体积与合并语义。

快照随安装包分发，是"新机器一装就有数据"的基础。它有两个容易被改坏的约束：

  1. **瘦身不能丢线路**：Gitee 单附件上限 100MB，`export_snapshot(slim=True)`
     删结果缓存、每对线路只留最新一天。删多一行就意味着一条线路永久缺失；
  2. **导入不能覆盖本地新数据**：快照里的 `fetched_at` 是打包时的旧时间，
     合并时本地版本必须优先，否则用户自己刚抓的数据会被旧快照顶掉。
"""

from __future__ import annotations

import gzip
import importlib.util
import sqlite3
from pathlib import Path

import pytest

from app.repos.cache_repo import CacheRepo


def _seed(cache: CacheRepo) -> None:
    cache.put_od("IOQ", "IZQ", "2026-12-01", ["v1"])
    cache.put_od("IOQ", "IZQ", "2026-12-05", ["v2"])  # 同线路的更新一天
    cache.put_od("IOQ", "TLU", "2026-12-03", ["v3"])
    cache.put_od("KQW", "ASE", "2026-12-02", [])  # 空响应也是一条有效线路
    cache.put_reach("v18|测试市|ABC|180|2026-12-01|GDC", {"points": []})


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


def test_slim_blanks_unused_fields_but_parses_identically(tmp_path: Path):
    """slim 快照要清掉解析器不用的字段（0 号 secret 占 payload 六成），
    保持 59 段结构，且解析结果逐字段一致 —— 不能为了小丢车次信息。"""
    import json

    from app.crawler.parser import parse_result
    from helpers import load_sample

    sample = load_sample()["result"]
    first = sample[0].split("|")
    assert len(first) == 59 and first[0], "夹具应带 59 字段且 0 号 secret 非空"
    assert len(first[0]) > 10, "夹具的 secret 应足够长，才能验证确实被清掉"

    src = CacheRepo(tmp_path / "src.db")
    src.put_od("IOQ", "IZQ", "2026-12-07", sample)
    snap_path = src.export_snapshot(tmp_path / "snap.db", slim=True)
    src.close()

    snap = CacheRepo(snap_path)
    got = snap.get_od("IOQ", "IZQ", "2026-12-07")
    assert got is not None
    slimmed = got[0]
    assert all(len(s.split("|")) == 59 for s in slimmed), "字段数必须保持 59（解析器自检）"
    assert all(s.split("|")[0] == "" for s in slimmed), "0 号 secret 必须被清空"
    stored = snap._conn.execute("SELECT payload FROM od_cache").fetchone()[0]
    assert first[0] not in stored, "secret 原值不能再出现在快照文件里"
    assert len(stored) < len(json.dumps(sample, ensure_ascii=False))

    def fingerprint(raw: list[str]):
        return [
            (t.code, t.train_no, t.from_code, t.to_code, t.dep, t.arr, t.minutes,
             [(k, v.get("price"), v.get("discount"), v.get("left")) for k, v in sorted(t.seats.items())])
            for t in parse_result(raw)
        ]

    assert fingerprint(slimmed) == fingerprint(sample), "裁剪后解析结果必须逐项一致"
    snap.close()


def test_slim_does_not_touch_malformed_payloads(tmp_path: Path):
    """坏 JSON / 非列表原样保留，导入时不崩。"""
    src = CacheRepo(tmp_path / "src.db")
    src.put_od("IOQ", "IZQ", "2026-12-07", ["not|a|valid|json"])
    with src._lock, src._conn:
        src._conn.execute(
            "UPDATE od_cache SET payload='{bad json' WHERE from_code='IOQ'"
        )
    snap_path = src.export_snapshot(tmp_path / "snap.db", slim=True)
    src.close()
    snap = CacheRepo(snap_path)
    assert snap.get_od("IOQ", "IZQ", "2026-12-07") is None
    assert snap.od_count() == 1
    snap.close()


def test_slim_keep_fields_derived_from_parser_schema():
    """保留字段必须从解析器 SCHEMA 派生（只排除不用的 secret），不能手抄漂移。"""
    from app.crawler.parser import SCHEMA
    from app.repos.cache_repo import SLIM_KEEP_FIELDS

    assert SLIM_KEEP_FIELDS == frozenset(v for k, v in SCHEMA.items() if k != "secret")
    assert 0 not in SLIM_KEEP_FIELDS, "0 号 secret 必须被裁掉"
    assert SCHEMA["prices"] in SLIM_KEEP_FIELDS and SCHEMA["yp_ex"] in SLIM_KEEP_FIELDS


def test_full_mother_backup_keeps_raw_fields_and_rejects_slim_source(tmp_path: Path):
    """全量母本备份保留未裁字段；误把瘦身库当母本时必须拒绝。"""
    from helpers import load_sample

    root = Path(__file__).resolve().parents[3]
    spec = importlib.util.spec_from_file_location(
        "backup_full_snapshot_test", root / "tools" / "backup_full_snapshot.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    sample = load_sample()["result"]
    raw_db = tmp_path / "raw.db"
    src = CacheRepo(raw_db)
    src.put_od("IOQ", "IZQ", "2026-12-07", sample)
    src.close()

    target, sha, size = mod.create_backup(raw_db, tmp_path / "backups")
    assert target.exists() and target.stat().st_size == size
    assert target.with_name(target.name + ".sha256").read_text(encoding="utf-8").startswith(sha)
    restored = tmp_path / "restored.db"
    restored.write_bytes(gzip.decompress(target.read_bytes()))
    con = sqlite3.connect(restored)
    payload = con.execute("SELECT payload FROM od_cache").fetchone()[0]
    con.close()
    first = __import__("json").loads(payload)[0].split("|")
    assert len(first) == 59 and first[0], "全量母本必须保留 0 号 secret 等未裁字段"

    slim_db = tmp_path / "slim.db"
    s = CacheRepo(tmp_path / "seed.db")
    s.put_od("IOQ", "IZQ", "2026-12-07", sample)
    s.export_snapshot(slim_db, slim=True)
    s.close()
    with pytest.raises(SystemExit):
        mod.create_backup(slim_db, tmp_path / "backups2")
