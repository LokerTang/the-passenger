"""冷启动队列：每次运行自动挑"当前数据最薄"的一座城市，跑一轮就收工。

配合定时任务使用，例如每 3 小时跑一次 —— 一天 8 轮、约 1000 次请求，
和一个人正常刷票的量级差不多，不会把 IP 跑废。

  python backend/scripts/build_queue.py            # 跑一轮
  python backend/scripts/build_queue.py --dry-run   # 只说要跑哪座城市
  python backend/scripts/build_queue.py --skip 乌鲁木齐,银川,西宁,海口,拉萨
                                                    # 先把远西放一边，补深省会枢纽
  python backend/scripts/build_queue.py --by points --threshold 300 \
      --skip 乌鲁木齐,银川,西宁,海口,拉萨
                                                    # 按「导出点数」挑最薄的一座
                                                    # （行数只说明查过，点数才是
                                                    #   手机上看得到 —— 见 docs/数据采集与限速策略.md）

**空城会自动跳下一座**：有些城市候选线路已经全查过、点数低是因为地理天花板
（昆明 57 组候选、3 小时只到 14 站），再跑只是 100% 命中缓存。build_snapshot
遇到这种情况退出码为 7（0 请求、不记冷却），本脚本会换下一座继续，最多试
--max-cities 座（默认 3）。所以一轮定时任务的实际产出是「找到第一座真的有待查
线路的城市并跑完」。
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.core.script_settings import script_settings  # noqa: E402
from app.repos.cache_repo import CacheRepo  # noqa: E402
from app.repos.station_repo import get_station_repo  # noqa: E402

# 优先覆盖的城市：先高频出发城市与省会（用户最可能先查自己所在的城市），再往其余铺
QUEUE = [
    # 首页默认城市与快捷入口，必须最优先覆盖（曾漏掉深圳/北京，移动端一打开就查不到）
    "深圳",
    "北京",
    "上海",
    "杭州",
    "成都",
    "武汉",
    "南京",
    "西安",
    "重庆",
    "长沙",
    "郑州",
    "天津",
    "青岛",
    "厦门",
    "昆明",
    "福州",
    "广州",
    "合肥",
    "济南",
    "南宁",
    "贵阳",
    "南昌",
    "石家庄",
    "太原",
    "兰州",
    "哈尔滨",
    "长春",
    "沈阳",
    "海口",
    "乌鲁木齐",
    "呼和浩特",
    "银川",
    "西宁",
    "拉萨",
    # 亲友所在地（用户指定固定锁 T0）：原先只有库内记录、不在导出队列，加入后才会被
    # 调度并随静态包导出；SLA 固定为 T0（见 T0_PINNED）。
    "邵阳",
    "常州",
    # 2026-12-25 SLA 空窗 + 全城滞后 ≤3 天，按「扩城」路径新纳入（首次抓取，先归 T2）
    "苏州",
    # 2026-12-25 第二轮扩城（SLA 空窗 + 全城滞后 ≤3 天，首次抓取，先归 T2）
    "东莞",
    # 2026-12-25 第三轮扩城（SLA 空窗 + 全城滞后 ≤3 天，首次抓取，先归 T2）
    "佛山",
    # 2026-12-25 第四轮扩城（SLA 空窗 + 全城滞后 ≤3 天，首次抓取，先归 T2）
    "无锡",
]

# 分层 SLA（天）：数据参考日期最多允许落后多少天。
# 为什么分层：每天把 29 城 5h 档全部刷到最新要 ~6087 次请求，而每小时 1 轮
# 历史供给只有 ~2600 次/天，平均落后会线性累积。热门/首页城市必须每天新鲜，
# 长尾允许旧几天；调度按「落后天数 / SLA 天数」挑最超期的一座，而不是挑绝对最旧。
# 四档刷新间隔（天）：T0/T1/T2/T3 = 5/7/10/13。
# 2026-12-23 由 1/2/4/7 放宽为 3/5/7/8；2026-12-25 进一步放宽为 5/7/10/13：
# 日供给追不上全城每日新鲜，紧档位只会让调度长期偏向头部城市；放宽后按周节奏
# 覆盖，同时保留亲友城市单独锁 T0（最短间隔 5 天）。
SLA_TIER_DAYS: tuple[int, int, int, int] = (5, 7, 10, 13)
SLA_T0, SLA_T1, SLA_T2, SLA_T3 = SLA_TIER_DAYS
# 固定锁 T0（不受真实热度排名影响，永远按最短间隔 SLA_T0=5 天刷）：
# 用户亲友所在地 —— 深圳、济南、邵阳、常州、西安。
T0_PINNED: tuple[str, ...] = ("深圳", "济南", "邵阳", "常州", "西安")
SLA_DAYS: dict[str, int] = {
    # T0 高频（5 天）：首页默认、快捷入口、一线枢纽，以及固定锁 T0 的亲友城市
    "深圳": SLA_T0, "北京": SLA_T0, "上海": SLA_T0, "广州": SLA_T0,
    "杭州": SLA_T0, "成都": SLA_T0,
    "济南": SLA_T0, "西安": SLA_T0, "邵阳": SLA_T0, "常州": SLA_T0,
    # T1 省会 / 热门旅游（7 天）
    "武汉": SLA_T1, "南京": SLA_T1, "重庆": SLA_T1, "长沙": SLA_T1, "郑州": SLA_T1,
    "天津": SLA_T1, "青岛": SLA_T1, "厦门": SLA_T1, "福州": SLA_T1, "合肥": SLA_T1,
    "南宁": SLA_T1, "昆明": SLA_T1, "贵阳": SLA_T1, "南昌": SLA_T1, "石家庄": SLA_T1,
    "太原": SLA_T1, "沈阳": SLA_T1,
    # T2 长尾（10 天）
    "兰州": SLA_T2, "哈尔滨": SLA_T2, "长春": SLA_T2, "呼和浩特": SLA_T2,
    # 扩城新城市（2026-12-25 首次抓取，先归 T2）
    "苏州": SLA_T2,
    "东莞": SLA_T2,
    "佛山": SLA_T2,
    "无锡": SLA_T2,
    # T3 远西（13 天）：导出时本来就被跳过，给了也排在最后；显式列全避免默认值突然变悲观
    "海口": SLA_T3, "乌鲁木齐": SLA_T3, "银川": SLA_T3, "西宁": SLA_T3, "拉萨": SLA_T3,
}
DEFAULT_SLA_DAYS = SLA_T2

# ---- 真实查询热度（前端 analytics.ts trackCity 打点的匿名城市计数器） ----
# 一个城市一个 Abacus 计数器：city-<城市简称 UTF-8 十六进制>，不认人、不存设备 id。
# 键必须满足 Abacus 的 ^[A-Za-z0-9_\-.]{3,64}$（百分号编码会 400）。
HEAT_NS = "the-passenger"
HEAT_ENDPOINT = "https://abacus.jasoncameron.dev"
HEAT_TTL_SECONDS = 6 * 3600
HEAT_MIN_TOTAL = 30  # 近 7 天加权样本太小时不拿它改 SLA，继续用手工分层表
HEAT_READ_TIMEOUT = 2.0
HEAT_READ_ATTEMPTS = 2
HEAT_READ_BACKOFF = 0.25
HEAT_READ_WORKERS = 4
HEAT_TAU_SECONDS = 7 * 86400  # EWMA 半衰约 4.85 天：累计计数按增量衰减，早期领先不会锁死
# Abacus 是累计计数器（不衰减、不重置）：原始值存 heat_json 作为下次求增量的基线，
# 真正用于 SLA 排名的是 heat_ewma_json（近 7 天衰减加权分）。
HEAT_META_KEY = "heat_json"
HEAT_META_AT = "heat_at"
HEAT_SCORE_KEY = "heat_ewma_json"
HEAT_SCORE_AT = "heat_ewma_at"


def heat_key(city: str) -> str:
    """与前端 analytics.ts::cityKey、tools/visit_stats.py::_city_key 同口径。"""
    name = (city or "").strip()
    if name.endswith("市"):
        name = name[:-1]
    if not name:
        return ""
    return "city-" + name.encode("utf-8").hex()


def heat_url(city: str, ns: str = HEAT_NS) -> str:
    return f"{HEAT_ENDPOINT}/get/{ns}/{urllib.parse.quote(heat_key(city), safe='')}"


def _read_heat_one(
    city: str, ns: str, timeout: float, attempts: int = HEAT_READ_ATTEMPTS
) -> int | None:
    """读一个城市的累计计数；404 表示还没人查过（0），瞬时错误退避重试。"""
    url = heat_url(city, ns)
    attempts = max(1, attempts)
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
            return int(data.get("value") or 0)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return 0
            if exc.code in (429, 500, 502, 503, 504) and attempt < attempts - 1:
                time.sleep(HEAT_READ_BACKOFF * (attempt + 1))
                continue
            return None
        except Exception:  # noqa: BLE001 网络不通/超时：不能当成 0
            if attempt < attempts - 1:
                time.sleep(HEAT_READ_BACKOFF * (attempt + 1))
                continue
            return None
    return None


def fetch_heat(cities: list[str], ns: str = HEAT_NS) -> dict[str, int] | None:
    """并发读取各城累计计数；任一城市失败就整体返回 None。

    部分失败的结果不能当完整样本（否则漏掉的城市会被当成没人查，且可能被缓存
    6 小时）；失败时由调用方沿用上一次完整结果或回退手工 SLA。
    """
    if not cities:
        return {}
    vals: dict[str, int] = {}
    with ThreadPoolExecutor(max_workers=min(HEAT_READ_WORKERS, len(cities))) as pool:
        futs = {pool.submit(_read_heat_one, c, ns, HEAT_READ_TIMEOUT): c for c in cities}
        for fut, city in futs.items():
            v = fut.result()
            if v is None:
                return None
            vals[city] = v
    return vals


def _parse_int_map(raw: str) -> dict[str, int] | None:
    try:
        parsed = json.loads(raw) if raw else None
        if isinstance(parsed, dict):
            return {str(k): int(v) for k, v in parsed.items()}
    except (TypeError, ValueError):
        pass
    return None


def _parse_float_map(raw: str) -> dict[str, float] | None:
    try:
        parsed = json.loads(raw) if raw else None
        if isinstance(parsed, dict):
            return {str(k): float(v) for k, v in parsed.items()}
    except (TypeError, ValueError):
        pass
    return None


def _parse_ts(raw: str) -> float | None:
    try:
        return float(raw) if raw else None
    except (TypeError, ValueError):
        return None


def _score_view(scores: dict[str, float] | None, cities: list[str]) -> dict[str, float] | None:
    if scores is None:
        return None
    wanted = set(cities)
    return {c: float(v) for c, v in scores.items() if c in wanted and float(v) > 0}


def load_heat(
    cities: list[str],
    cache: "CacheRepo | None" = None,
    ns: str = HEAT_NS,
    now: float | None = None,
    tau: float = HEAT_TAU_SECONDS,
) -> dict[str, float] | None:
    """读取并更新「近 7 天指数衰减」的查询热度分。

    累计计数器只存基线；每轮 delta = 当前 - 上次（计数被重置时取当前值），
    score = score * exp(-Δt/τ) + delta。首次只建基线（score=0），不把历史累计
    当成本轮热度；样本不足时调用方回退手工 SLA。网络失败不改写任何基线/分数。
    """
    own = cache is None
    if cache is None:
        cache = CacheRepo(script_settings().db_path)
    try:
        stamp = time.time() if now is None else float(now)
        prev_raw = _parse_int_map(cache.get_meta(HEAT_META_KEY))
        raw_at = _parse_ts(cache.get_meta(HEAT_META_AT))
        scores_prev = _parse_float_map(cache.get_meta(HEAT_SCORE_KEY))
        score_at = _parse_ts(cache.get_meta(HEAT_SCORE_AT))
        if prev_raw is not None and raw_at is not None and 0 <= stamp - raw_at < HEAT_TTL_SECONDS:
            return _score_view(scores_prev, cities)
        fresh = fetch_heat(cities, ns)
        if fresh is None:
            return _score_view(scores_prev, cities) if scores_prev is not None else None
        scores = dict(scores_prev or {})
        if score_at is not None and stamp > score_at and tau > 0:
            decay = math.exp(-(stamp - score_at) / tau)
            scores = {c: max(0.0, float(v)) * decay for c, v in scores.items()}
        for city in cities:
            cur = int(fresh.get(city, 0))
            delta = 0
            if prev_raw is not None and city in prev_raw:
                before = int(prev_raw[city])
                delta = cur - before if cur >= before else cur
            # 首次纳入本轮集合的城市没有上一轮基线：本轮只建基线，不能把历史累计当增量
            if delta > 0:
                scores[city] = scores.get(city, 0.0) + delta
        wanted = set(cities)
        scores = {c: float(v) for c, v in scores.items() if c in wanted and v > 0}
        cache.set_meta(
            HEAT_META_KEY,
            json.dumps({c: int(fresh.get(c, 0)) for c in cities}, ensure_ascii=False),
        )
        cache.set_meta(HEAT_META_AT, str(int(stamp)))
        cache.set_meta(HEAT_SCORE_KEY, json.dumps(scores, ensure_ascii=False))
        cache.set_meta(HEAT_SCORE_AT, str(int(stamp)))
        return scores
    finally:
        if own:
            cache.close()


def _lock_t0(sla: dict[str, int]) -> dict[str, int]:
    """把亲友城市固定锁在 T0：无论热度排名如何，都不许降档。"""
    for city in T0_PINNED:
        sla[city] = SLA_T0
    return sla


def sla_from_heat(heat: dict[str, float] | None) -> dict[str, int] | None:
    """按真实查询热度给有热度的城市重排 SLA，样本不足返回 None（用手工表）。

    Top 6 → T0（5 天）；其次 12 座 → T1（7 天）；再其次 10 座 → T2（10 天）；
    其余有热度的 → T3（13 天）。没有任何热度记录的城市保留手工 SLA_DAYS 基线
    （避免冷门但重要的城市被直接饿死）；亲友城市最后由 `_lock_t0` 强制锁回 T0。
    """
    if not heat:
        return None
    pos = [
        (str(city), float(n))
        for city, n in heat.items()
        if isinstance(n, (int, float)) and not isinstance(n, bool) and n > 0
    ]
    if len(pos) < 2 or sum(n for _, n in pos) < HEAT_MIN_TOTAL:
        return None

    order = {city: i for i, city in enumerate(QUEUE)}

    def rank_key(item: tuple[str, float]):
        city, n = item
        return (-n, order.get(city, 10_000), city)

    pos.sort(key=rank_key)
    out = dict(SLA_DAYS)
    for rank, (city, _n) in enumerate(pos):
        if rank < 6:
            out[city] = SLA_T0
        elif rank < 18:
            out[city] = SLA_T1
        elif rank < 28:
            out[city] = SLA_T2
        else:
            out[city] = SLA_T3
    return _lock_t0(out)


def coverage() -> dict[str, int]:
    settings = script_settings()
    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(settings.db_path)
    counts: dict[str, int] = defaultdict(int)
    import sqlite3

    con = sqlite3.connect(settings.db_path)
    try:
        for (code,) in con.execute("SELECT from_code FROM od_cache"):
            st = repo.get(code)
            if st:
                counts[st.city] += 1
    finally:
        con.close()
        cache.close()
    return counts


def exported_points() -> dict[str, int]:
    """各城在静态包里的导出点数（手机端真正能看到的站数）。

    为什么不让 build_queue 继续只用 OD 行数：青岛一轮把行数从 109 补到 164，
    导出点数 183 一个没变（补的全是 3 小时够不到的普速方向）；郑州 122→213 行
    则真的 +112 点。行数只说明查过，点数才是覆盖。
    """
    import json

    index = BACKEND.parent / "frontend" / "public" / "static-data" / "index.json"
    if not index.exists():
        return {}
    try:
        cities = json.loads(index.read_text(encoding="utf-8")).get("cities", [])
    except ValueError:
        return {}
    return {str(c.get("city")): int(c.get("points") or 0) for c in cities}


def done_cities() -> set[str]:
    """已经被标记「跑满」的城市：可达线路全部查完，线路数不会再涨。"""
    cache = CacheRepo(script_settings().db_path)
    try:
        return cache.done_cities()
    finally:
        cache.close()


def clear_done(city: str) -> int:
    cache = CacheRepo(script_settings().db_path)
    try:
        return cache.clear_city_done(city)
    finally:
        cache.close()


SLA_ATTEMPT_KEY = "sla_last_attempt_json"


def load_sla_attempts() -> dict[str, float]:
    """各城最近一次被 SLA 调度实际尝试的时间戳，用于同分轮换。"""
    cache = CacheRepo(script_settings().db_path)
    try:
        raw = cache.get_meta(SLA_ATTEMPT_KEY)
    finally:
        cache.close()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, float] = {}
    for city, ts in data.items():
        try:
            out[str(city)] = float(ts)
        except (TypeError, ValueError):
            continue
    return out


def mark_sla_attempt(city: str, ts: float | None = None) -> None:
    """记下这座城市刚被尝试过，使其在同逾期比例的城市里排到后面。"""
    now = time.time() if ts is None else ts
    attempts = load_sla_attempts()
    attempts[city] = now
    # 只保留 30 天内的记录，避免无限增长
    attempts = {c: t for c, t in attempts.items() if now - t <= 30 * 86400}
    cache = CacheRepo(script_settings().db_path)
    try:
        cache.set_meta(SLA_ATTEMPT_KEY, json.dumps(attempts, ensure_ascii=False))
    finally:
        cache.close()


def freshness(
    folder: Path | None = None, today: date | None = None
) -> dict[str, int]:
    """各城数据的参考日期，做成 yyyymmdd 整数：**越小越旧**。

    为什么需要这个口径：覆盖广度已经到顶了 —— 昆明/呼和浩特/沈阳连着一轮只差
    个位数条线路（0~2 次请求）。库存的问题不再是「站不够多」，而是「车次太旧」：
    默认查询日期是明天，而 `cache_reuse_days` 原来放 30 天，于是每轮都在复用
    一两周前的时刻表，导出 reference_date 停在 12-07、而当天已经是 12-14。

    **reference_date 为空/null 表示「全是当天新抓的数据」**（`stale_dates` 为空，
    reach_service 只在借用旧日期时才写它）。这种城是最新鲜的，必须按今天入库 ——
    之前直接跳过，导致刚刷完的 6 城从候选里消失、再也不会被 SLA 调度。
    """
    import json

    out: dict[str, int] = {}
    root = folder or (BACKEND.parent / "frontend" / "public" / "static-data")
    fresh_value = int((today or date.today()).strftime("%Y%m%d"))
    for f in root.glob("*.json"):
        if f.name == "index.json":
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        # 取 3 小时档：界面默认档位，也是用户最常看的那一档。
        # v16 起各档由同一批车次派生，reference_date 五档一致；缺 3 档时回退 5 档。
        raw = (data.get("3") or data.get("5") or {}).get("reference_date")
        digits = str(raw or "").replace("-", "")
        if len(digits) == 8 and digits.isdigit():
            out[f.stem] = int(digits)
        else:
            # null/缺失 = 没借用任何旧日期 = 全量当天新数据
            out[f.stem] = fresh_value
    return out


def _ref_day(value: int) -> date | None:
    try:
        return datetime.strptime(str(value), "%Y%m%d").date()
    except (TypeError, ValueError):
        return None


def lag_days(value: int, today: date | None = None) -> int | None:
    """参考日期落后今天几天；解析不了返回 None。"""
    d = _ref_day(value)
    if d is None:
        return None
    return ((today or date.today()) - d).days


def describe(
    city: str,
    counts: dict[str, int],
    by: str,
    sla_map: dict[str, int] | None = None,
) -> str:
    """打印这一城的当前状态，各口径说法不一样。"""
    if by in ("freshness", "sla"):
        v = counts.get(city)
        if not v:
            return "参考日期未知"
        s = str(v)
        base = f"数据参考 {s[:4]}-{s[4:6]}-{s[6:]}"
        if by == "sla":
            age = lag_days(v)
            sla = (sla_map or SLA_DAYS).get(city, DEFAULT_SLA_DAYS)
            if age is not None:
                base += f"（滞后 {age} 天 / SLA {sla} 天）"
        return base
    unit = "点" if by == "points" else "条线路"
    hit = sum(x for k, x in counts.items() if k.startswith(city))
    return f"当前 {hit} {unit}"


def pick_sla(
    counts: dict[str, int],
    skip: set[str] | None = None,
    today: date | None = None,
    sla_map: dict[str, int] | None = None,
    last_attempted: dict[str, float] | None = None,
) -> str | None:
    """按分层 SLA 挑下一座：逾期比例 = 落后天数 / SLA 天数 最大者。

    - 只有 `落后天数 >= SLA` 才算待刷；全部达标返回 None（这一轮不用跑）。
    - 同比例时 SLA 短的优先（更热门），其次更旧；再按「最近一次尝试时间」
      最久远的优先（没试过 = 0 最先），最后按 QUEUE 顺序，保证结果确定。
      加尝试时间是为了防止某座城参考日期卡住不前进（或只发 2 个请求的微刷新）
      时每轮都重复选它：轮过一次就排到同分城市的后面。
    - `counts` 里没有的城（未导出/远西）不参与，`skip` 里的城直接跳过。
    """
    skip = skip or set()
    attempted = last_attempted or {}
    day = today or date.today()
    candidates: list[tuple[float, int, float, int, int, str]] = []
    for idx, city in enumerate(QUEUE):
        if city in skip or city not in counts:
            continue
        age = lag_days(counts[city], day)
        if age is None:
            continue
        sla = (sla_map or SLA_DAYS).get(city, DEFAULT_SLA_DAYS)
        if age < sla:
            continue
        candidates.append(
            (-(age / sla), sla, float(attempted.get(city, 0.0)), -age, idx, city)
        )
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][5]


def pick(counts: dict[str, int], threshold: int, skip: set[str] | None = None) -> str | None:
    """挑下一座城市：优先**完全没覆盖**的城市，其次覆盖最少的。

    早先按 QUEUE 顺序返回第一座未达阈值的城市，结果会先把已有城市从 90 补到
    110，迟迟轮不到零记录的新城——目标是"铺开 30 城"时这条路走不通。
    改为按覆盖量升序（同量再按 QUEUE 顺序），零记录城市自然最先跑。

    skip 是"已经跑满"的城市（可达线路全部查完，只是总量到不了阈值）：
    它们的线路数再也不会涨，放进候选里只会让队列反复空跑。
    """
    skip = skip or set()
    candidates: list[tuple[int, int, str]] = []
    for idx, city in enumerate(QUEUE):
        if city in skip:
            continue
        hit = sum(v for k, v in counts.items() if k.startswith(city))
        if hit < threshold:
            candidates.append((hit, idx, city))
    if not candidates:
        return None
    candidates.sort(key=lambda x: (x[0], x[1]))
    return candidates[0][2]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--threshold", type=int, default=110, help="少于多少条线路算「还没跑够」")
    ap.add_argument(
        "--budget", type=int, default=280,
        help="本轮最多请求数（默认 280，覆盖最大城 267 组，一轮刷完一城；"
        "速率不变，只是把单轮从 10 分钟延长到约 24 分钟，消掉冷却/整点空转）",
    )
    ap.add_argument("--hours", type=float, default=5.0,
                    help="传给 build_snapshot 的档位（默认 5 小时；抓取始终扫 5 小时档）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--max-cities",
        type=int,
        default=3,
        help="一轮最多试几座城市。空城（候选线路已查完）会自动换下一座，"
        "每次不占冷却，但也是几十秒的往返；默认 3",
    )
    ap.add_argument(
        "--by",
        choices=("rows", "points", "freshness", "sla"),
        default="rows",
        help="按什么挑城市：rows=OD 行数（旧行为），points=导出点数（用户看到的覆盖），"
        "freshness=数据参考日期最旧（刷新车次；不看 done 标记），"
        "sla=分层 SLA 逾期比例（T0 5 天/T1 7 天/T2 10 天/T3 13 天；"
        "只挑已超期的；深圳/济南/邵阳/常州/西安固定锁 T0）",
    )
    ap.add_argument(
        "--no-heat",
        action="store_true",
        help="不用真实查询热度调 SLA（默认 --by sla 会读匿名城市计数器，样本不足/不可达时自动回退手工表）",
    )
    ap.add_argument("--forget", default="", help="逗号分隔，清掉这些城市的「已跑满」标记，让它们重新进队列")
    ap.add_argument(
        "--skip",
        default="",
        help="逗号分隔，这次先跳过这些城市。用途：远西城市（乌鲁木齐/银川/西宁/海口/拉萨）"
        "3 小时可达线路天然只有个位数，导出时本来就会被跳过（<10 站），不值得排在枢纽前面；"
        "先把卡在 120 条档的省会补深",
    )
    ap.add_argument("--force", action="store_true", help="转发给 build_snapshot：忽略冷却闸，立刻开跑（不推荐）")
    args = ap.parse_args()

    if args.forget:
        forget = [c.strip() for c in args.forget.replace("，", ",").split(",") if c.strip()]
        touched = sum(clear_done(c) for c in forget)
        print(f"已清除 {touched} 个「已跑满」标记：{'、'.join(forget)}")

    counts = coverage()
    by = args.by
    threshold = args.threshold
    if by == "points":
        points = exported_points()
        if not points:
            print("没有 static-data/index.json，先跑 export_static.py 才能按点数挑")
            return 1
        # 队列里没被导出的城市（远西那几座）记 0 点；用 --skip 排除它们，
        # 否则会被当成"最薄"反复选中
        counts = {city: points.get(city) for city in QUEUE if city in points}
    elif by in ("freshness", "sla"):
        fresh = freshness()
        if not fresh:
            print("没有 static-data/*.json，先跑 export_static.py 才能按新鲜度挑")
            return 1
        counts = fresh
        # 日期当阈值没意义（全部视为「都需要刷」）；没过导出的城市（远西五城）
        # 不参与，否则它们的 0 会被 pick 当成「最旧」
        threshold = 99_999_999
    # 真实热度 SLA：只有 --by sla 且读到足够样本时才覆盖手工表，否则原样使用
    sla_map = SLA_DAYS
    if by == "sla" and not args.no_heat:
        heat = load_heat([c for c in QUEUE if c in counts])
        derived = sla_from_heat(heat)
        if derived:
            rank_idx = {c: i for i, c in enumerate(QUEUE)}
            hot = sorted(
                ((c, float(n)) for c, n in (heat or {}).items() if n > 0),
                key=lambda kv: (-kv[1], rank_idx.get(kv[0], 10_000)),
            )[:5]
            total = sum(float(n) for n in (heat or {}).values() if n > 0)
            print(
                f"SLA 按真实查询热度调整（近 7 天加权样本 {total:.0f} 次；最热："
                + "、".join(f"{c}{n:.0f}" for c, n in hot)
                + "）"
            )
            sla_map = derived
        else:
            print("SLA 使用手工分层表（近 7 天热度样本不足或计数服务不可达）")
    done = done_cities()
    manual_skip = {c.strip() for c in args.skip.replace("，", ",").split(",") if c.strip()}
    if by in ("freshness", "sla"):
        # 「候选线路查完」和「车次够不够新」是两个维度：一座城可能早就查满了，
        # 但数据是一周前的 —— 那正该重抓。所以这两个口径都不看 done 标记。
        done = {c for c in dict.fromkeys(QUEUE) if c not in counts} | manual_skip
    if manual_skip:
        print(f"本轮跳过：{'、'.join(sorted(manual_skip))}")

    attempts = load_sla_attempts() if by == "sla" else {}

    def next_city(blocked: set[str]) -> str | None:
        if by == "sla":
            return pick_sla(counts, blocked, sla_map=sla_map, last_attempted=attempts)
        return pick(counts, threshold, blocked)

    city = next_city(done | manual_skip)
    if city is None:
        if by == "sla":
            print("所有已导出城市都在 SLA 窗口内，本轮不用刷")
        else:
            print(f"队列里的城市都已达到阈值或已跑满（跑满 {len(done)} 座），没有要跑的了")
        return 0

    tried: list[str] = []
    blocked_this_round = set(manual_skip)
    while True:
        print(
            f"下一座：{city}（{describe(city, counts, by, sla_map)}）"
            + (f"（已试 {len(tried)} 座空城）" if tried else "")
        )

        if args.dry_run:
            return 0

        cmd = [
            sys.executable,
            str(BACKEND / "scripts" / "build_snapshot.py"),
            "--cities",
            city,
            "--hours",
            str(args.hours),
            "--budget",
            str(args.budget),
        ]
        if args.force:
            cmd.append("--force")
        proc = subprocess.run(cmd, cwd=str(BACKEND.parent))
        if proc.returncode not in (3, 4):
            # 只有真的跑过才记尝试（3=冷却拒绝、4=并发退让都算没跑）。
            # 记下来后同逾期比例的城市里它会排到后面，避免卡在一座城上反复微刷新。
            mark_sla_attempt(city)
            if by == "sla":
                attempts[city] = time.time()
        if proc.returncode != 7:
            return proc.returncode

        # 7 = 这座城市的候选线路已经全部查过（0 请求、不占冷却）。换下一座。
        tried.append(city)
        blocked_this_round.add(city)
        if len(tried) >= args.max_cities:
            print(
                f"连着试了 {'、'.join(tried)}，都没有待查线路，本轮收工。"
                f"这些城 5 小时可达方向天然就少（或候选线路已全部查完），不是抓漏了。",
            )
            return 0
        city = next_city(done | blocked_this_round)
        if city is None:
            print(f"连着试了 {'、'.join(tried)}，队列里再没有可推进的城市了")
            return 0


if __name__ == "__main__":
    sys.exit(main())
