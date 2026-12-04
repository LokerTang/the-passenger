"""本地缓存仓储（SQLite，WAL）。

两层缓存：
  od_cache    —— 单对 OD 的原始响应，是"少发请求"的根本；一次查询会填入几百条
  reach_cache —— 整次查询的聚合结果，同参数重复搜索直接命中

设计取舍：od_cache 存**原始字符串**而不是解析结果。这样解析器升级后可以零网络重放，
既能重算历史数据，也方便把线上真实响应沉淀成回归测试。
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1


class CacheRepo:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._path = db_path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=15)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY, value TEXT
                );
                CREATE TABLE IF NOT EXISTS od_cache (
                    from_code  TEXT NOT NULL,
                    to_code    TEXT NOT NULL,
                    travel_date TEXT NOT NULL,
                    payload    TEXT NOT NULL,
                    fetched_at INTEGER NOT NULL,
                    PRIMARY KEY (from_code, to_code, travel_date)
                );
                CREATE INDEX IF NOT EXISTS idx_od_fetched ON od_cache(fetched_at);
                CREATE TABLE IF NOT EXISTS reach_cache (
                    cache_key  TEXT PRIMARY KEY,
                    result_json TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS station_hsr (
                    code      TEXT PRIMARY KEY,
                    has_hsr   INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS probe_cache (
                    code       TEXT NOT NULL,
                    travel_date TEXT NOT NULL,
                    has_hsr    INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (code, travel_date)
                );
                CREATE TABLE IF NOT EXISTS city_rep (
                    city       TEXT PRIMARY KEY,
                    code       TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                """
            )
            self._conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )

    # ---------------------------------------------------------------- #
    def get_od(self, from_code: str, to_code: str, travel_date: str) -> tuple[list[str], int] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload, fetched_at FROM od_cache WHERE from_code=? AND to_code=? AND travel_date=?",
                (from_code, to_code, travel_date),
            ).fetchone()
        if not row:
            return None
        try:
            payload = json.loads(row["payload"])
        except json.JSONDecodeError:
            return None
        return payload, int(row["fetched_at"])

    def put_od(self, from_code: str, to_code: str, travel_date: str, payload: list[str]) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO od_cache(from_code,to_code,travel_date,payload,fetched_at) "
                "VALUES(?,?,?,?,?)",
                (from_code, to_code, travel_date, json.dumps(payload, ensure_ascii=False), int(time.time())),
            )

    def get_od_nearby(
        self, from_code: str, to_code: str, travel_date: str, max_days: int
    ) -> tuple[list[str], str] | None:
        """取最近若干天内、同一对起终站的数据（跨日复用）。

        为什么要这个：时刻表一周都不会变，变的只是余票和折扣；而本产品判断的是
        「能不能到、要多久」。如果严格按日期查缓存，用户第二天打开就会全部失效，
        触发整城重抓 —— 既慢又必定撞风控。
        """
        if max_days <= 0:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT travel_date, payload FROM od_cache "
                "WHERE from_code=? AND to_code=? "
                "AND ABS(julianday(travel_date) - julianday(?)) <= ? "
                "ORDER BY ABS(julianday(travel_date) - julianday(?)) ASC, fetched_at DESC LIMIT 1",
                (from_code, to_code, travel_date, max_days, travel_date),
            ).fetchone()
        if not row:
            return None
        try:
            return json.loads(row["payload"]), row["travel_date"]
        except json.JSONDecodeError:
            return None

    def od_count(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM od_cache").fetchone()[0])

    # ---------------------------------------------------------------- #
    def get_reach(self, key: str, ttl_seconds: int) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT result_json, created_at FROM reach_cache WHERE cache_key=?", (key,)
            ).fetchone()
        if not row:
            return None
        if time.time() - int(row["created_at"]) > ttl_seconds:
            return None
        try:
            return json.loads(row["result_json"])
        except json.JSONDecodeError:
            return None

    def put_reach(self, key: str, payload: dict) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO reach_cache(cache_key,result_json,created_at) VALUES(?,?,?)",
                (key, json.dumps(payload, ensure_ascii=False), int(time.time())),
            )

    # ---------------------------------------------------------------- #
    def get_meta(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)", (key, value))

    # ---------------------------------------------------------------- #
    def mark_hsr(self, codes: list[str], has_hsr: bool) -> None:
        """记录"某站是否有高铁/动车停靠"，作为后续候选筛除的依据。"""
        if not codes:
            return
        now = int(time.time())
        with self._lock, self._conn:
            self._conn.executemany(
                "INSERT OR REPLACE INTO station_hsr(code, has_hsr, updated_at) VALUES(?,?,?)",
                [(c, 1 if has_hsr else 0, now) for c in codes],
            )

    def known_non_hsr(self) -> set[str]:
        with self._lock:
            rows = self._conn.execute("SELECT code FROM station_hsr WHERE has_hsr=0").fetchall()
        return {r["code"] for r in rows}

    def known_hsr(self) -> set[str]:
        """已经确认有 G/D/C 停靠的车站 —— 用来挑每座城市的代表站。"""
        with self._lock:
            rows = self._conn.execute("SELECT code FROM station_hsr WHERE has_hsr=1").fetchall()
        return {r["code"] for r in rows}

    def get_reps(self) -> dict[str, str]:
        """每座城市已选定的代表站。记住它，避免"学到新高铁站→换站→缓存全丢"的漂移。"""
        with self._lock:
            rows = self._conn.execute("SELECT city, code FROM city_rep").fetchall()
        return {r["city"]: r["code"] for r in rows}

    def set_reps(self, mapping: dict[str, str]) -> None:
        if not mapping:
            return
        now = int(time.time())
        with self._lock, self._conn:
            self._conn.executemany(
                "INSERT OR REPLACE INTO city_rep(city, code, updated_at) VALUES(?,?,?)",
                [(c, code, now) for c, code in mapping.items()],
            )

    def forget_rep(self, city: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM city_rep WHERE city=?", (city,))

    def clear_reps(self) -> int:
        """挑选规则变更后，之前记住的代表站要作废重选。"""
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM city_rep")
            return cur.rowcount or 0

    def clear_non_hsr(self) -> int:
        """清掉"无高铁"的标记。

        这个标记曾经会被误判写脏：某个站在当前时长阈值内没有车次，就被当成"没有高铁"，
        于是代表站一路退化到小站。清空后重新学习。
        """
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM station_hsr WHERE has_hsr=0")
            return cur.rowcount or 0

    def get_probe(self, code: str, travel_date: str, max_days: int = 0) -> bool | None:
        """探测结果同样跨日复用：一座城市有没有高铁，不会因为日期变了就变。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT has_hsr FROM probe_cache "
                "WHERE code=? AND ABS(julianday(travel_date) - julianday(?)) <= ? "
                "ORDER BY ABS(julianday(travel_date) - julianday(?)) ASC, updated_at DESC LIMIT 1",
                (code, travel_date, max_days, travel_date),
            ).fetchone()
        return None if not row else bool(row["has_hsr"])

    def put_probe(self, code: str, travel_date: str, has_hsr: bool) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO probe_cache(code,travel_date,has_hsr,updated_at) VALUES(?,?,?,?)",
                (code, travel_date, 1 if has_hsr else 0, int(time.time())),
            )

    # ---------------------------------------------------------------- #
    def export_snapshot(self, target: Path) -> Path:
        """把缓存导出成一个可随包分发的快照库（冷启动数据）。"""
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            dest = sqlite3.connect(str(target))
            try:
                self._conn.backup(dest)
            finally:
                dest.close()
        return target

    def import_snapshot(self, source: Path) -> int:
        """把随包快照并入本地库；已存在的 OD 保留本地版本。

        坑：SQLite 不允许在事务里 ATTACH，所以这里临时关掉隐式事务，
        否则会报 `database snap is locked`（而这个错误又很容易被上层吞掉，
        表现就是"程序能开，但离线数据一条都没进来"）。
        """
        if not source.exists():
            return 0

        stamp = f"{source.stat().st_mtime:.0f}-{source.stat().st_size}"
        if self.get_meta("snapshot_stamp") == stamp:
            return 0  # 这份快照已经导入过

        with self._lock:
            previous = self._conn.isolation_level
            self._conn.isolation_level = None  # 自动提交，ATTACH 才能执行
            try:
                self._conn.execute("ATTACH DATABASE ? AS snap", (str(source),))
                try:
                    cur = self._conn.execute(
                        "INSERT OR IGNORE INTO od_cache "
                        "SELECT from_code,to_code,travel_date,payload,fetched_at FROM snap.od_cache"
                    )
                    moved = cur.rowcount or 0
                    self._conn.execute(
                        "INSERT OR IGNORE INTO reach_cache SELECT cache_key,result_json,created_at "
                        "FROM snap.reach_cache"
                    )
                finally:
                    self._conn.execute("DETACH DATABASE snap")
            finally:
                self._conn.isolation_level = previous

        self.set_meta("snapshot_stamp", stamp)
        return moved

    def purge_expired(self, keep_days: int = 14) -> int:
        cutoff = int(time.time()) - keep_days * 86400
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM od_cache WHERE fetched_at < ?", (cutoff,))
            self._conn.execute("DELETE FROM reach_cache WHERE created_at < ?", (cutoff,))
            return cur.rowcount or 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()
