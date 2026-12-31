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
import re
import sqlite3
import threading
import time
from pathlib import Path

from app.crawler.parser import SCHEMA as PARSER_SCHEMA

log = logging.getLogger(__name__)

PROBE_VER = 3  # 探测口径版本：3 = 全城发车量；2 = 多枢纽求和；1/0 = 旧的 0/1 布尔
SCHEMA_VERSION = 1
# 快照 payload 瘦身格式版本：起始 1 = 只保留解析器 SCHEMA 引用的字段，其余置空。
SLIM_FORMAT_VERSION = 1

# 快照瘦身保留的字段下标：直接从解析器 SCHEMA 派生（不手抄），
# 这样解析器以后新增/调整下标会自动纳入保留集，不会出现「解析器要了但瘦身丢了」。
# 0 号字段 secret（响应签名，解析器不用）占 payload 约 60%，被置空；字段总数不变
# （仍是 59 段），旧客户端/解析器的 55–70 字段自检不会被破坏。
SLIM_KEEP_FIELDS = frozenset(v for k, v in PARSER_SCHEMA.items() if k != "secret")


def slim_payload_text(payload_text: str) -> str:
    """把车次原始串里解析器不用的字段置空，保持 59 字段管道结构。"""
    try:
        items = json.loads(payload_text)
    except (TypeError, json.JSONDecodeError):
        return payload_text
    if not isinstance(items, list) or not items:
        return payload_text
    out: list = []
    changed = False
    for item in items:
        if not isinstance(item, str):
            out.append(item)
            continue
        parts = item.split("|")
        if len(parts) < 2:
            out.append(item)
            continue
        kept = "|".join(parts[i] if i in SLIM_KEEP_FIELDS else "" for i in range(len(parts)))
        if kept != item:
            changed = True
        out.append(kept)
    if not changed:
        return payload_text
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


class CacheRepo:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._path = db_path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=15)
        self._conn.row_factory = sqlite3.Row
        # 写入（put_od/put_reach）会 set 这个事件，后台维护线程防抖后跑按代清理
        self.gc_event = threading.Event()
        self._init_schema()

    def _init_schema(self) -> None:
        required = {"meta", "od_cache", "reach_cache", "station_hsr", "probe_cache", "city_rep"}
        with self._lock:
            # 读 PRAGMA 不抢写锁：桌面端启动时后台抓取任务可能正在写同一个库，
            # 旧实现在这里无条件 PRAGMA/建表/写 schema_version，会被卡到 database is locked
            # 或因等待写锁超时让本地服务 40 秒都起不来（v0.6.3 实际踩到）。
            mode_row = self._conn.execute("PRAGMA journal_mode").fetchone()
            mode = str(mode_row[0]).lower() if mode_row else ""
            if mode != "wal":
                self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            tables = {
                str(r[0])
                for r in self._conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            meta_ver = None
            if "meta" in tables:
                row = self._conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
                meta_ver = str(row[0]) if row else None
            cols = (
                {str(r[1]) for r in self._conn.execute("PRAGMA table_info(probe_cache)")}
                if "probe_cache" in tables
                else set()
            )
            if (
                required <= tables
                and "probe_ver" in cols
                and meta_ver == str(SCHEMA_VERSION)
            ):
                # 已初始化好的库：启动阶段零写事务，抓取任务在跑也能秒开
                return
            with self._conn:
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
                    -- 选站时按出发站统计/列举目的地（od_counts_from、od_to_codes），
                    -- 没有这个索引就是全表扫：8530 条 / 128 MB，每次查询都要扫一遍
                    CREATE INDEX IF NOT EXISTS idx_od_from ON od_cache(from_code);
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
                        probe_ver  INTEGER NOT NULL DEFAULT 0,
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
                # 老库缺少 probe_ver 列（早期只存 0/1 布尔），补上后旧记录会重探一次
                cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(probe_cache)")}
                if "probe_ver" not in cols:
                    self._conn.execute(
                        "ALTER TABLE probe_cache ADD COLUMN probe_ver INTEGER NOT NULL DEFAULT 0"
                    )
                self._conn.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )

    # ---------------------------------------------------------------- #
    def _maintenance_conn(self) -> sqlite3.Connection:
        """维护操作（ATTACH / VACUUM / 大删）专用的短命连接。

        以前这些操作用主连接并把 `isolation_level` 临时改成 None ——
        主连接是全程共享的，一旦另一协程/线程此刻在写，事务边界就混了，
        可能半提交。独立连接终会关闭，主连接的事务状态永远不被改动。
        """
        conn = sqlite3.connect(str(self._path), timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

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

    def put_od(
        self,
        from_code: str,
        to_code: str,
        travel_date: str,
        payload: list[str],
        fetched_at: int | None = None,
    ) -> None:
        ts = int(time.time()) if fetched_at is None else int(fetched_at)
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO od_cache(from_code,to_code,travel_date,payload,fetched_at) "
                "VALUES(?,?,?,?,?)",
                (from_code, to_code, travel_date, json.dumps(payload, ensure_ascii=False), ts),
            )
        self.gc_event.set()

    def get_od_nearby(
        self, from_code: str, to_code: str, travel_date: str, max_days: int
    ) -> tuple[list[str], str] | None:
        """取最近若干天内、同一对起终站的数据（跨日复用）。

        为什么要这个：时刻表一周都不会变，变的只是余票和折扣；而本产品判断的是
        「能不能到、要多久」。如果严格按日期查缓存，用户第二天打开就会全部失效，
        触发整城重抓 —— 既慢又必定撞风控。

        排序里第一个条件是 `LENGTH(payload) <= 2`（即 `[]`），意思是**非空优先**：
        窗口内只要有一天真查到过车次，就不该被另一天的空响应当成「没有直达」。
        这条和 12-09 那次事故是同一类：空响应被当成结论，整座城市静默消失。
        代价是可能展示一份几天前的时刻表 —— 在 30 天窗口里，时刻表基本不变，
        比"能到的城市突然查不到"轻得多。
        """
        if max_days <= 0:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT travel_date, payload FROM od_cache "
                "WHERE from_code=? AND to_code=? "
                "AND ABS(julianday(travel_date) - julianday(?)) <= ? "
                "ORDER BY (LENGTH(payload) <= 2) ASC, "
                "ABS(julianday(travel_date) - julianday(?)) ASC, fetched_at DESC LIMIT 1",
                (from_code, to_code, travel_date, max_days, travel_date),
            ).fetchone()
        if not row:
            return None
        try:
            return json.loads(row["payload"]), row["travel_date"]
        except json.JSONDecodeError:
            return None

    def get_od_nearby_info(
        self, from_code: str, to_code: str, travel_date: str, max_days: int
    ) -> tuple[list[str], str, int, int, float] | None:
        """同 get_od_nearby，额外返回 (payload, 来源日期, fetched_at, 空响应确认次数, 日期差天)。

        低产方向剪枝的阶梯 TTL 需要知道这对线路历史上确认过几次空响应；
        排序口径与 get_od_nearby 完全一致（非空优先 → 最近日期 → 最新抓取）。
        """
        if max_days <= 0:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT travel_date, payload, fetched_at, "
                "ABS(julianday(travel_date) - julianday(?)) AS gap_days, "
                "(SELECT COUNT(*) FROM od_cache e WHERE e.from_code=? AND e.to_code=? "
                " AND LENGTH(e.payload) <= 2) AS empty_count "
                "FROM od_cache WHERE from_code=? AND to_code=? "
                "AND ABS(julianday(travel_date) - julianday(?)) <= ? "
                "ORDER BY (LENGTH(payload) <= 2) ASC, "
                "ABS(julianday(travel_date) - julianday(?)) ASC, fetched_at DESC LIMIT 1",
                (travel_date, from_code, to_code, from_code, to_code, travel_date, max_days, travel_date),
            ).fetchone()
        if not row:
            return None
        try:
            payload = json.loads(row["payload"])
        except json.JSONDecodeError:
            return None
        return (
            payload,
            row["travel_date"],
            int(row["fetched_at"]),
            int(row["empty_count"] or 0),
            float(row["gap_days"] or 0.0),
        )

    def pick_empty_probe_targets(
        self,
        targets: set[tuple[str, str]],
        travel_date: str,
        max_days: int,
        min_age_seconds: int,
        limit: int,
        now: int | None = None,
    ) -> set[tuple[str, str]]:
        """挑出本轮要复验的旧空响应线路（最多 limit 条，按上次抓取时间最旧优先）。

        只挑在低产剪枝窗口内、最近一次空响应确认早于 min_age_seconds 的线路；
        调用方让这些线路绕过空响应复用重新联网，用来发现新开直达车。
        """
        if not targets or max_days <= 0 or min_age_seconds <= 0 or limit <= 0:
            return set()
        stamp = int(time.time()) if now is None else int(now)
        origins = sorted({a for a, _ in targets})
        marks = ",".join("?" * len(origins))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT from_code, to_code, MAX(fetched_at) AS last_fetch FROM od_cache "
                f"WHERE from_code IN ({marks}) AND LENGTH(payload) <= 2 "
                f"AND ABS(julianday(travel_date) - julianday(?)) <= ? "
                f"GROUP BY from_code, to_code",
                (*origins, travel_date, max_days),
            ).fetchall()
        cutoff = stamp - min_age_seconds
        candidates: list[tuple[int, tuple[str, str]]] = []
        for r in rows:
            pair = (r["from_code"], r["to_code"])
            last = int(r["last_fetch"] or 0)
            if pair in targets and last <= cutoff:
                candidates.append((last, pair))
        candidates.sort(key=lambda item: (item[0], item[1]))
        return {pair for _, pair in candidates[:limit]}

    def od_rows_from(
        self, codes: list[str], travel_date: str, max_days: int
    ) -> list[tuple[str, str, list[str], str]]:
        """某几座出发站 → 任意目的地，在跨日复用窗口内每条线路取一份有效响应。

        供「一次中转估算」使用：中转枢纽到目的地是**别城出发**的 OD，
        不在本次查询抓取的线路里，只能读库里已有的原始响应。

        取数规则与 get_od_nearby 一致：非空优先 → 最接近目标日期 → 最新抓取。
        空 payload 不返回（它对"能不能到"没有正面证据）。
        """
        if not codes or max_days <= 0:
            return []
        marks = ",".join("?" * len(codes))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT from_code, to_code, travel_date, payload FROM od_cache "
                f"WHERE from_code IN ({marks}) "
                f"AND ABS(julianday(travel_date) - julianday(?)) <= ?",
                (*codes, travel_date, max_days),
            ).fetchall()
        if not rows:
            return []

        def _gap(d: str) -> float:
            try:
                from datetime import date

                a = date.fromisoformat(travel_date)
                b = date.fromisoformat(d)
                return abs((a - b).days)
            except ValueError:
                return 9999.0

        best: dict[tuple[str, str], tuple[tuple, str, list[str], str]] = {}
        for r in rows:
            payload_text = r["payload"]
            if len(payload_text) <= 2:  # "[]" 空响应
                continue
            try:
                payload = json.loads(payload_text)
            except json.JSONDecodeError:
                continue
            if not isinstance(payload, list) or not payload:
                continue
            key = (r["from_code"], r["to_code"])
            rank = (_gap(r["travel_date"]), r["travel_date"])
            cur = best.get(key)
            if cur is None or rank < cur[0]:
                best[key] = (rank, r["from_code"], payload, r["travel_date"])
        return [(v[1], k[1], v[2], v[3]) for k, v in best.items()]

    def od_count(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) FROM od_cache").fetchone()[0])

    def od_to_codes(self, from_code: str) -> set[str]:
        """某座城市已经查过哪些「目的地车站」。

        目的地代表站一旦换人，缓存键就对不上 —— 实测南京 111 个候选里
        只有 43 个能命中，因为历史用的是全椒/马鞍山东这些站，
        而新规则按名字挑了滁州北/当涂东。选站时优先复用查过的站，
        等价于把已有数据用满，且不影响结果（12306 会把到达站扩展成整城）。
        """
        rows = self._conn.execute(
            "SELECT DISTINCT to_code FROM od_cache WHERE from_code=?", (from_code,)
        ).fetchall()
        return {r["to_code"] for r in rows}

    def od_counts_from(self, codes: list[str]) -> dict[str, int]:
        """每个站作为出发站已经抓过多少条线路。

        选出发代表站时用它做「缓存优先」判断：历史数据在哪个站，
        就继续用那个站，否则换成别的站会让整批缓存键失效。
        实测贵阳北有 125 条数据，但探测趟数比贵阳东只少 1（37 对 38），
        纯按趟数会选到贵阳东，整城覆盖率变成 0。
        """
        if not codes:
            return {}
        marks = ",".join("?" * len(codes))
        rows = self._conn.execute(
            f"SELECT from_code, COUNT(*) AS n FROM od_cache WHERE from_code IN ({marks}) GROUP BY from_code",
            codes,
        ).fetchall()
        return {r["from_code"]: int(r["n"]) for r in rows}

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
        self.gc_event.set()

    # ---------------------------------------------------------------- #
    # 入口站提示：让结果缓存键带上入口站，又不必在命缓存前联网选站。
    # 上一次真正选中过哪个站就记下来；下一次查缓存时先用它拼键，命中直接返回
    # （零网络延迟）。没记录/对不上时走完整流程，选完后覆盖这条提示。
    _ORIGIN_HINT_PREFIX = "origin_hint:"

    def get_origin_hint(self, city: str) -> str:
        return self.get_meta(f"{self._ORIGIN_HINT_PREFIX}{city}")

    def set_origin_hint(self, city: str, code: str) -> None:
        if city and code:
            self.set_meta(f"{self._ORIGIN_HINT_PREFIX}{city}", code)

    # ---------------------------------------------------------------- #
    def get_meta(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)", (key, value))

    # ---------------------------------------------------------------- #
    # 队列收尾标记：某城的可达线路已经全部查完（不是被预算截断）。
    # 低覆盖城市（哈尔滨 70 组、长春 98 组）受地理半径限制永远够不到 110 的阈值，
    # 没有这个标记的话，队列每轮都会重新挑它，100% 命中缓存、白耗一轮。
    _QUEUE_DONE_PREFIX = "queue_done:"

    def mark_city_done(self, city: str) -> None:
        self.set_meta(f"{self._QUEUE_DONE_PREFIX}{city}", str(int(time.time())))

    def done_cities(self) -> set[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT key FROM meta WHERE key LIKE ?", (f"{self._QUEUE_DONE_PREFIX}%",)
            ).fetchall()
        return {r["key"][len(self._QUEUE_DONE_PREFIX):] for r in rows}

    def clear_city_done(self, city: str | None = None) -> int:
        with self._lock, self._conn:
            if city is None:
                cur = self._conn.execute(
                    "DELETE FROM meta WHERE key LIKE ?", (f"{self._QUEUE_DONE_PREFIX}%",)
                )
            else:
                cur = self._conn.execute(
                    "DELETE FROM meta WHERE key=?", (f"{self._QUEUE_DONE_PREFIX}{city}",)
                )
            return cur.rowcount or 0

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
        """已经确认有高字头（X/G/T/K/D/C）停靠的车站 —— 用来挑每座城市的代表站。"""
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
                "SELECT has_hsr, probe_ver FROM probe_cache "
                "WHERE code=? AND ABS(julianday(travel_date) - julianday(?)) <= ? "
                "ORDER BY ABS(julianday(travel_date) - julianday(?)) ASC, updated_at DESC LIMIT 1",
                (code, travel_date, max_days, travel_date),
            ).fetchone()
        return None if not row else bool(row["has_hsr"])

    def get_probe_count(self, code: str, travel_date: str, max_days: int = 0) -> int | None:
        """同上，但返回"探测航线上有几趟高字头"，用于比较哪座站才是真枢纽。

        列名沿用 has_hsr，存的值从 0/1 改成趟数。

        关键：只认当前口径（probe_ver >= PROBE_VER）的记录。旧版本存的是 0/1 布尔，
        直接当趟数用会让所有老城市"趟数打平"，于是又退回到站名排序，
        石家庄北/兰州东这些次站照样被选中——修复等于没生效。
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT has_hsr, probe_ver FROM probe_cache "
                "WHERE code=? AND ABS(julianday(travel_date) - julianday(?)) <= ? "
                "ORDER BY ABS(julianday(travel_date) - julianday(?)) ASC, updated_at DESC LIMIT 1",
                (code, travel_date, max_days, travel_date),
            ).fetchone()
        if not row:
            return None
        if int(row["probe_ver"] or 0) < PROBE_VER:
            return None  # 旧口径：当作没探过，重新探测
        return int(row["has_hsr"] or 0)

    def put_probe(self, code: str, travel_date: str, has_hsr: bool | int) -> None:
        """has_hsr 允许直接传趟数（>1）；传 bool 时按 0/1 存，行为与旧版一致。

        写入时打上当前口径版本：老记录没有版本号，读出来会被当成"口径已过期"重探。
        """
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO probe_cache"
                "(code,travel_date,has_hsr,probe_ver,updated_at) VALUES(?,?,?,?,?)",
                (code, travel_date, int(has_hsr), PROBE_VER, int(time.time())),
            )

    # ---------------------------------------------------------------- #
    def export_snapshot(self, target: Path, slim: bool = True) -> Path:
        """把缓存导出成一个可随包分发的快照库（冷启动数据）。

        slim 做了三件事，都是为了让发布包能塞进 Gitee 单附件 100MB 的上限：
          * 删掉 reach_cache —— 它是聚合产物，首次查询会从 od_cache 本地重算，
            实测占 41MB（194MB → 150MB）；
          * 同一对线路只保留最新一天 —— 时刻表按日期重复抓过多次，
            老日期只是冗余，实测再省 14MB（150MB → 135MB）；
          * 车次串里解析器不用的字段置空（0 号 secret 约占 payload 60%），
            保持 59 字段结构不变、线路一条不丢；快照库从 ~119MB 降到 ~27MB，
            gzip 后约 5MB（首次启动下载从 ~63MB 降到几 MB）。
        覆盖的线路数不变（每对至少留一条），只是不再保留历史日期。
        """
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            dest = sqlite3.connect(str(target))
            try:
                self._conn.backup(dest)
            finally:
                dest.close()
        if slim:
            dest = sqlite3.connect(str(target))
            try:
                dest.execute("DELETE FROM reach_cache")
                dest.execute(
                    "DELETE FROM od_cache WHERE rowid IN ("
                    "SELECT o.rowid FROM od_cache o WHERE o.travel_date < ("
                    "SELECT MAX(travel_date) FROM od_cache x "
                    "WHERE x.from_code=o.from_code AND x.to_code=o.to_code))"
                )
                dest.commit()
                # 字段裁剪：与原库解耦（先 backup 再改副本，源库不动）
                rows = dest.execute("SELECT rowid, payload FROM od_cache").fetchall()
                updates = []
                for rid, payload in rows:
                    slimmed = slim_payload_text(payload)
                    if slimmed != payload:
                        updates.append((slimmed, rid))
                if updates:
                    dest.executemany("UPDATE od_cache SET payload=? WHERE rowid=?", updates)
                    dest.commit()
                dest.isolation_level = None
                dest.execute("VACUUM")
            finally:
                dest.close()
        return target

    def audit_station_hsr(self, apply: bool = True) -> dict:
        """按 od_cache 反查并纠正 station_hsr 误标（定期体检，构建/导出时自动跑）。

        规则见 app/services/station_health.py：该站自身确在 X/G/T/K/D/C 里出现 → 翻正；
        只由空响应/查无结果得出的负标记 → 删除；有非空证据但确实无高铁 → 保留。
        """
        from app.services.station_health import fix_station_hsr

        with self._lock:
            return fix_station_hsr(self._conn, apply=apply)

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
            # 独立连接上操作：主连接可能正被其它协程使用，不能改它的 isolation_level
            conn = self._maintenance_conn()
            moved = 0
            try:
                conn.execute("ATTACH DATABASE ? AS snap", (str(source),))
                try:
                    cur = conn.execute(
                        "INSERT OR IGNORE INTO main.od_cache "
                        "SELECT from_code,to_code,travel_date,payload,fetched_at FROM snap.od_cache"
                    )
                    moved = cur.rowcount or 0
                    # 老快照可能没有 reach_cache 表（它是派生结果，可本地重算）。
                    # 直接 SELECT 会抛 no such table，导致整份快照（连 OD 一起）导入失败。
                    has_reach = conn.execute(
                        "SELECT 1 FROM snap.sqlite_master WHERE type='table' AND name='reach_cache'"
                    ).fetchone()
                    if has_reach:
                        conn.execute(
                            "INSERT OR IGNORE INTO main.reach_cache SELECT cache_key,result_json,created_at "
                            "FROM snap.reach_cache"
                        )
                finally:
                    conn.execute("DETACH DATABASE snap")
            finally:
                conn.close()

        self.set_meta("snapshot_stamp", stamp)
        return moved

    def purge_expired(self, keep_days: int = 14) -> int:
        """清理**派生结果缓存**（reach_cache）中过期的整次查询结果。

        只清 reach_cache 是有意的：它是聚合产物，删了下次查询会从 od_cache 本地
        重算，代价很小。od_cache 存的是昂贵抓来的原始响应，且随包快照导入时会
        沿用原始 `fetched_at`——按时间删它，可能把刚导入的老快照一并清掉。
        od_cache 的膨胀交给 `enforce_size_limit` 按"最久未用"裁剪。
        """
        cutoff = int(time.time()) - keep_days * 86400
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM reach_cache WHERE created_at < ?", (cutoff,))
            return cur.rowcount or 0

    def gc_old_generations(
        self,
        *,
        od_keep: int = 1,
        reach_keep: int = 1,
        batch: int = 500,
        dry_run: bool = False,
    ) -> dict:
        """按代清理旧数据（**不按系统日期**，只看同组有没有更新过）。

        · od_cache：按 (from_code, to_code) 分组，`DENSE_RANK` 按 fetched_at 排名；
          只删 rank > od_keep 的旧代。只有一代（无论多老）不动；同一代多行全保留。
        · reach_cache：按维度 (版本|城市|入口站|分钟|车种) 分组，只保留最新
          reach_keep 个 created_at 代；格式异常/旧前缀的键不碰。
        · 维护连接独立、busy_timeout 短、分批短事务；抢不到锁立即停，下次续跑。
        """
        batch = max(1, int(batch))
        od_keep = max(0, int(od_keep))
        reach_keep = max(0, int(reach_keep))
        result = {
            "od_deleted": 0,
            "reach_deleted": 0,
            "od_remaining": 0,
            "reach_remaining": 0,
            "dry_run": bool(dry_run),
            "locked": False,
        }
        conn = self._maintenance_conn()
        try:
            conn.execute("PRAGMA busy_timeout=800")
            try:
                total_od = int(conn.execute("SELECT COUNT(*) FROM od_cache").fetchone()[0])
            except sqlite3.OperationalError:
                result["locked"] = True
                return result

            od_ids: list[int] = []
            if od_keep > 0 and total_od:
                try:
                    rows = conn.execute(
                        "SELECT rowid FROM ("
                        "  SELECT rowid, DENSE_RANK() OVER ("
                        "    PARTITION BY from_code, to_code ORDER BY fetched_at DESC"
                        "  ) AS gen FROM od_cache"
                        ") WHERE gen > ?",
                        (od_keep,),
                    ).fetchall()
                    od_ids = [int(r[0]) for r in rows]
                except sqlite3.OperationalError:
                    result["locked"] = True

            if dry_run:
                result["od_deleted"] = len(od_ids)
                result["od_remaining"] = max(0, total_od - len(od_ids))
            else:
                deleted = 0
                for i in range(0, len(od_ids), batch):
                    chunk = od_ids[i : i + batch]
                    marks = ",".join("?" * len(chunk))
                    try:
                        conn.execute(f"DELETE FROM od_cache WHERE rowid IN ({marks})", chunk)
                        deleted += len(chunk)
                    except sqlite3.OperationalError:
                        result["locked"] = True
                        break
                result["od_deleted"] = deleted
                try:
                    result["od_remaining"] = int(
                        conn.execute("SELECT COUNT(*) FROM od_cache").fetchone()[0]
                    )
                except sqlite3.OperationalError:
                    result["od_remaining"] = max(0, total_od - deleted)

            try:
                total_reach = int(conn.execute("SELECT COUNT(*) FROM reach_cache").fetchone()[0])
            except sqlite3.OperationalError:
                result["locked"] = True
                total_reach = 0

            reach_ids: list[int] = []
            if reach_keep > 0 and total_reach:
                try:
                    rows = conn.execute(
                        "SELECT rowid, cache_key, created_at FROM reach_cache"
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []
                    result["locked"] = True
                groups: dict[tuple, list[tuple[int, int]]] = {}
                for row in rows:
                    key = str(row[1] or "")
                    parts = key.split("|")
                    # 只处理 vNN|城市|入口站|分钟|日期|车种；旧格式/畸形键原样保留
                    if len(parts) != 6 or not re.fullmatch(r"v\d+", parts[0]):
                        continue
                    dim = (parts[0], parts[1], parts[2], parts[3], parts[5])
                    groups.setdefault(dim, []).append((int(row[0]), int(row[2])))
                for items in groups.values():
                    stamps = sorted({ts for _, ts in items}, reverse=True)
                    if len(stamps) <= reach_keep:
                        continue
                    cutoff = stamps[reach_keep - 1]
                    reach_ids.extend(rid for rid, ts in items if ts < cutoff)

            if dry_run:
                result["reach_deleted"] = len(reach_ids)
                result["reach_remaining"] = max(0, total_reach - len(reach_ids))
            else:
                deleted = 0
                if not result["locked"]:
                    for i in range(0, len(reach_ids), batch):
                        chunk = reach_ids[i : i + batch]
                        marks = ",".join("?" * len(chunk))
                        try:
                            conn.execute(
                                f"DELETE FROM reach_cache WHERE rowid IN ({marks})", chunk
                            )
                            deleted += len(chunk)
                        except sqlite3.OperationalError:
                            result["locked"] = True
                            break
                result["reach_deleted"] = deleted
                try:
                    result["reach_remaining"] = int(
                        conn.execute("SELECT COUNT(*) FROM reach_cache").fetchone()[0]
                    )
                except sqlite3.OperationalError:
                    result["reach_remaining"] = max(0, total_reach - deleted)

            if not dry_run:
                try:
                    conn.execute(
                        "INSERT OR REPLACE INTO meta(key, value) VALUES('gc_last_at', ?)",
                        (str(int(time.time())),),
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO meta(key, value) VALUES('gc_last_result', ?)",
                        (json.dumps(result, ensure_ascii=False),),
                    )
                except sqlite3.OperationalError:
                    pass
        finally:
            conn.close()

        if result["od_deleted"] or result["reach_deleted"]:
            log.info(
                "按代清理旧缓存：OD %d 条 / 结果 %d 条（剩余 %d / %d）",
                result["od_deleted"],
                result["reach_deleted"],
                result["od_remaining"],
                result["reach_remaining"],
            )
        return result

    def _truncate_wal(self) -> None:
        """把 WAL 合并回主库并截断，否则删除操作会先写进 WAL，反而撑大占用。"""
        try:
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass

    def _main_size_mb(self) -> float:
        try:
            return self._path.stat().st_size / 1048576
        except OSError:
            return 0.0

    def db_size_mb(self) -> float:
        try:
            total = self._path.stat().st_size
            # WAL 模式下游离内容在 -wal 文件里，一并算上才是真实占用
            for suffix in ("-wal", "-shm"):
                p = Path(str(self._path) + suffix)
                if p.exists():
                    total += p.stat().st_size
            return total / 1048576
        except OSError:
            return 0.0

    def enforce_size_limit(self, max_mb: int, batch: int = 500) -> int:
        """库体积超上限时，按 `fetched_at` 从旧到新删除 od_cache，尽量把文件缩回去。

        用 LRU 而不是按时间硬删：热门城市的数据总在更新，冷门城市自然被淘汰，
        既不误删随包快照，也能给长期使用的库封顶。

        关键防呆（v0.6.3 桌面端打不开的事故）：
          · 删除产物先落 WAL，VACUUM 的产物也在 WAL，必须 checkpoint 才真正释放；
            但并发抓取进程占着写锁/存在读事务时 checkpoint 会返回 busy，主文件体积
            根本不降。旧实现按「主文件仍超限」无限循环，每轮 VACUUM 400 MB 要数秒，
            会把桌面端启动拖到 40 秒超时，甚至一路删空 od_cache。
          · 现在只做有限轮（最多 5 轮）；每轮后若体积没下降（并发写者占锁）立刻停，
            绝不继续删；且维护连接 busy_timeout 只有 1 秒，抢不到锁就放弃本轮。
          · 调用方（桌面启动）已改为后台线程执行，不再阻塞服务就绪。
        """
        conn = self._maintenance_conn()
        try:
            conn.execute("PRAGMA busy_timeout=1000")
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.OperationalError:
                pass
        finally:
            conn.close()
        if self._main_size_mb() <= max_mb:
            return 0
        deleted = 0
        for _ in range(5):
            before = self._main_size_mb()
            if before <= max_mb:
                break
            conn = self._maintenance_conn()
            try:
                conn.execute("PRAGMA busy_timeout=1000")
                try:
                    cur = conn.execute(
                        "DELETE FROM od_cache WHERE rowid IN "
                        "(SELECT rowid FROM od_cache ORDER BY fetched_at ASC LIMIT ?)",
                        (batch,),
                    )
                except sqlite3.OperationalError:
                    break
                n = cur.rowcount or 0
                if not n:
                    break
                deleted += n
                try:
                    conn.execute("VACUUM")
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.OperationalError:
                    # 并发抓取/查询占着锁：已删的本轮批次照常生效，但不再继续删
                    break
            finally:
                conn.close()
            if self._main_size_mb() >= before:
                # 删了但文件没缩（checkpoint busy）：绝不能下一轮继续删
                break
        if deleted:
            log.info("本地库超过 %d MB，按最久未用清理 %d 条 OD 记录", max_mb, deleted)
        return deleted

    def clear_results(self) -> int:
        """清空派生结果缓存（reach_cache）。od_cache 保留，下次查询本地重算。"""
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM reach_cache")
            n = cur.rowcount or 0
        self._truncate_wal()
        return n

    def clear_all(self) -> int:
        """清空全部缓存（结果 + 原始 OD + 探测结论），相当于"重新攒数据"。"""
        with self._lock, self._conn:
            n = 0
            for table in ("reach_cache", "od_cache", "station_hsr"):
                cur = self._conn.execute(f"DELETE FROM {table}")
                n += cur.rowcount or 0
        self._truncate_wal()
        with self._lock:
            conn = self._maintenance_conn()
            try:
                conn.execute("VACUUM")
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                conn.close()
        return n

    def stats(self) -> dict:
        """诊断用的表级统计。"""
        with self._lock:
            def count(table: str) -> int:
                try:
                    return self._conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                except sqlite3.Error:
                    return -1

            return {
                "od_cache": count("od_cache"),
                "reach_cache": count("reach_cache"),
                "station_hsr": count("station_hsr"),
            }

    def close(self) -> None:
        with self._lock:
            self._conn.close()
