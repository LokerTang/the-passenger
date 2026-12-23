"""可达性查询编排：地理粗筛 -> 并发抓取 -> 时长精筛 -> 省市区县聚合。

三段式漏斗是本项目的核心：
  * 粗筛只负责"少发请求"，绝不用来砍结果（因子宁松勿紧）
  * 抓取全程可中断、可续用缓存、风控即刻熔断
  * 聚合在内存里完成，毫秒级
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter, defaultdict
from datetime import date as date_cls, datetime, timedelta
from typing import Awaitable, Callable

from app.core.config import Settings
from app.core.errors import BadRequest, BudgetExhausted, UpstreamBlocked
from app.crawler.client import TwelveClient
from app.crawler.parser import DEFAULT_TRAIN_TYPES, HSR_PREFIX, Train, parse_result
from app.geo.isochrone import compute_isochrones
from app.services.transfer import plan_transfers, transfer_for_tier
from app.repos.cache_repo import CacheRepo
from app.repos.station_repo import City, Station, StationRepo, haversine_km

log = logging.getLogger(__name__)

Emit = Callable[[dict], Awaitable[None]]

# 用于探测"这个站有没有高铁"的远端枢纽：北京西、上海虹桥、广州南
PROBE_HUBS = ("BXP", "AOH", "IZQ")
# 代表站挑选规则版本：改规则就升这里，让旧的记忆作废
# v5: 负标记曾由「空响应」得出（安顺西被标黑 → 安顺整城消失），
#     升版本触发一次 clear_non_hsr，把存量客户端里的脏标记一并清掉。
REP_RULE_VERSION = "hub-first-v5"
ORIGIN_STATION_LIMIT = 1
PROBE_STATION_LIMIT = 4
# 车种的规范顺序。缓存键里拼的是这几个字母，必须与传入顺序无关：
# 前端传 ["D","G"] 和 ["G","D"] 语义完全一样，却会拼出两个键，
# 一次查询白抓一遍、还多占一份缓存。按固定顺序归一后同一个请求只有一个键。
# 顺序按 2026 版《列车车次编排规定》速度从高到低：X→G→T→K→D→C（S 市郊明确不纳入）。
# 默认请求的键后缀为 "XGTKDC"。
TRAIN_ORDER = {t: i for i, t in enumerate(HSR_PREFIX)}
# 入口站最多试几个：死站会让整座城市静默归零，宁可多花几次探测
ANCHOR_TRIES = 3
# 中转估算第二段读枢纽城市的已缓存 OD 时，固定至少放宽到 30 天（与离线导出一致）。
# 若跟着 cache_reuse_days（桌面 7 / 快照构建 3）走：快照构建会把「0 条中转」的结果
# 写进共享结果缓存，2 小时内桌面/离线导出跟着一起没有中转（v0.6.0 前已踩过）。
TRANSFER_HUB_REUSE_DAYS = 30
MAX_TRAINS_PER_STATION = 6

# 界面支持的时长档位（小时）。v16 起抓取只扫最高档（5 小时），其余档位
# 由同一批原始车次按分钟截止过滤派生 —— 一次请求同时得到五档结果。
TIER_HOURS = (1, 2, 3, 4, 5)


class OfflineMiss(Exception):
    """离线模式下缓存未命中，且不能联网去补。"""


class ReachService:
    def __init__(self, settings: Settings, repo: StationRepo, cache: CacheRepo, client: TwelveClient):
        self.settings = settings
        self.repo = repo
        self.cache = cache
        self.client = client

    # ---------------------------------------------------------------- #
    def normalize_date(self, value: str | None) -> str:
        today = date_cls.today()
        if not value:
            return (today + timedelta(days=1)).isoformat()
        try:
            d = datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError as exc:
            raise BadRequest("日期格式应为 YYYY-MM-DD") from exc
        if d < today or d > today + timedelta(days=14):
            raise BadRequest(f"仅支持查询 {today} 至 {today + timedelta(days=14)} 之间的车次")
        return d.isoformat()

    # ---------------------------------------------------------------- #
    async def search(
        self,
        origin: str,
        max_minutes: int,
        date: str | None,
        train_types: list[str] | None,
        force_refresh: bool,
        emit: Emit,
    ) -> dict:
        started = time.perf_counter()
        travel_date = self.normalize_date(date)
        types = sorted(
            {t.upper() for t in (train_types or DEFAULT_TRAIN_TYPES) if t.upper() in TRAIN_ORDER},
            key=lambda t: TRAIN_ORDER[t],
        )
        if not types:
            raise BadRequest("车种只能是 X/G/T/K/D/C 的组合")
        if max_minutes < 30 or max_minutes > self.settings.max_minutes_limit:
            raise BadRequest(f"时长阈值需在 30–{self.settings.max_minutes_limit} 分钟之间")

        city = self.repo.resolve_city(origin)
        # 聚合口径一改就必须升版本号，否则用户会继续命中旧口径的缓存结果
        # 版本前缀：结果结构有变就升，让旧缓存失效（重算只读 od_cache，不联网）
        # v10: query 增加 departures（实际出发站统计）
        # v11: 出发代表站改为按探测趟数选（原先会选到石家庄北/兰州东这类次站，
        #      主站的高铁线路被漏掉），旧结果作废重算
        # v12: 选站改为「缓存优先」。旧结果里有一批是代表站漂移时算出来的
        #      （南京 111 个候选只覆盖 43 个、贵阳整城为 0），键里没有版本信息，
        #      不升版本的话用户在 2 小时内会继续命中这些残缺结果。
        #      重算只读 od_cache，不联网，单城 0.2~0.3 秒。
        # v13: 修掉「空响应被当成无高铁证据」导致的代表站漂移。受影响的结果
        #      里 4h/5h 会整片丢站（贵阳 4h 比 3h 少 10 站），必须重算。
        # v14: 离线导出改为「缓存优先」选入口站（原先按站名选，抓取在重庆西、
        #      导出用重庆北，192 条线路离线未命中）。入口变了结果就变，旧键作废。
        # v15: cache_reuse_days 从 30 收到 7（快照构建另用 3）。这个参数**会改变结果**：
        #      12-14 16:29 那次导出用 7 天窗口，把南京/西安/厦门/昆明等 8 城算成 0 站
        #      并写进 reach_cache；之后把窗口改回 30 天也没用 —— 键里没有这个维度，
        #      两小时 TTL 内继续命中那份坏结果，导出直接缩水一半（7497 → 3418 点）。
        # v16: 抓取与档位解耦 —— 只扫最高档（默认 5 小时），其余档位从同一批原始
        #      车次派生。一次抓取算好五档并**分档位**写入 reach_cache（不省存储：
        #      1–5 小时各一条），同城换档查询直接命中，不再每档各扫一遍。
        #      派生结果与逐档独立抓取等价（只是半径更完整，不会更少），但缓存键
        #      前缀必须升：旧 v15 的单档键是用旧口径算的，混用会拿到缺档结果。
        #      桌面端实时查询与离线导出走同一条路径，口径保持一致。
        # v19: 中转估算的枢纽 OD 固定按 30 天窗口读；v18 在快照构建（3 天窗口）下
        #      会把「0 条中转」写进共享结果缓存被桌面/离线导出复用
        # v18: 2026 版车次编排改革（12-28 第二批）：车种扩为 X/G/T/K/D/C，
        #      默认口径变了，旧结果只有旧编号 G/D/C 必须整体重算
        # v17: 缓存键加入入口站编码（v16 键不含入口站：换入口站后 2 小时内
        #      会命中旧入口算出的结果）。入口站编码不现算 —— 现算就得先联网探测，
        #      命缓存的请求反而要等网络。用 meta 里记下的「上次入口站」拼键，
        #      没有记录就当作未命中，走完整流程后在写入时补上。
        #      入口站选出来后写入 meta，之后的键都用它。
        type_suffix = "".join(types)
        origin_hint = self.cache.get_origin_hint(city.name)
        if not origin_hint:
            # 没有提示时用「库里数据最多的站」猜一个（纯本地查询，与选站函数的
            # 缓存优先分支同口径，不联网）。猜不到就用占位符，照样走一次缓存查询
            # —— 结果自然是未命中，不影响后续完整流程。
            counts = self.cache.od_counts_from([st.code for st in city.stations])
            usable = [
                (code, n) for code, n in counts.items() if n > 0 and self.repo.get(code) is not None
            ]
            if usable:
                origin_hint = max(usable, key=lambda x: x[1])[0]
        cache_key = f"v19|{city.name}|{origin_hint or '-'}|{max_minutes}|{travel_date}|{type_suffix}"
        if not force_refresh:
            hit = self.cache.get_reach(cache_key, self.settings.cache_ttl_minutes * 60)
            if hit:
                # 注意：这里不能用 done —— done 是"任务终结"相位，前端收到就会关闭流，
                # 结果事件反而收不到了。
                await emit({"phase": "cache", "done": 1, "total": 1, "message": "命中本地缓存"})
                hit["stats"]["cached"] = True
                hit["stats"]["elapsed"] = round(time.perf_counter() - started, 2)
                return hit

        # 要算的档位：界面标准档位（受配置上限约束）+ 本次请求的档位。
        # 扫描半径取其中最高档；请求 1 小时也扫 5 小时，这样一次抓取就把五档都备齐。
        tiers = sorted(
            {h * 60 for h in TIER_HOURS if h * 60 <= self.settings.max_minutes_limit}
            | {max_minutes}
        )
        scan_minutes = max(tiers)

        # 1) 确定出发车站
        await emit({"phase": "origin", "done": 0, "total": 1, "message": f"正在确认 {city.name} 的高铁站"})
        origins = await self._pick_origin_stations(city, travel_date)
        if not origins:
            raise BadRequest(f"{city.name} 暂未探测到高铁站，请换一个出发城市")
        # 记住入口站：下一次查结果缓存时不必重新选站（见上方 v17 键说明）
        self.cache.set_origin_hint(city.name, origins[0].code)
        origin_code = origins[0].code

        # 2) 地理粗筛（按最高档构造线路）
        pairs = self._build_pairs(city, origins, scan_minutes)
        total = len(pairs)
        # 低产方向复验配额：过旧的空响应线路每轮最多挑 empty_probe_budget 条重查
        probe_targets: set[tuple[str, str]] = set()
        if (
            not self.settings.offline
            and self.settings.empty_reuse_days > self.settings.cache_reuse_days
            and self.settings.empty_probe_days > 0
            and self.settings.empty_probe_budget > 0
        ):
            probe_targets = self.cache.pick_empty_probe_targets(
                {(o.code, d.code) for o, d, _ in pairs},
                travel_date,
                max_days=self.settings.empty_reuse_days,
                min_age_seconds=self.settings.empty_probe_days * 86400,
                limit=self.settings.empty_probe_budget,
            )
        await emit(
            {
                "phase": "querying",
                "done": 0,
                "total": total,
                "message": f"{len(origins)} 个出发站，{total} 组线路待查（扫描 {scan_minutes // 60} 小时档，其余档位派生）",
            }
        )

        # 3) 并发抓取：一次取回最高档原始车次；进度事件只按本次请求的档位统计
        found_all, stats = await self._fetch_all(
            city,
            pairs,
            travel_date,
            types,
            scan_minutes,
            total,
            emit,
            progress_minutes=max_minutes,
            probe_targets=probe_targets,
        )
        stats["scan_minutes"] = scan_minutes

        # 4) 中转估算：只用库里已缓存的枢纽→目的地线路，不发任何请求。
        #    结果按档位裁剪（总时长 <= 档位、且终点在该档没有直达）。
        transfers_all = self._plan_transfers(city, found_all, travel_date, types, scan_minutes)

        # 5) 逐档派生 + 聚合：同一批车次按分钟截断，每档都是完整结果
        payloads: dict[int, dict] = {}
        for tier in tiers:
            tier_found = self._derive_found(found_all, tier)
            payload = self._aggregate(city, tier, travel_date, types, tier_found, stats, origins)
            direct_cities = {item["station"].city_norm for item in tier_found.values()}
            tier_transfers = transfer_for_tier(transfers_all, tier, direct_cities)
            payload["transfers"] = tier_transfers
            payload["stats"]["transfer_count"] = len(tier_transfers)
            payload["stats"]["derived"] = tier != scan_minutes
            payload["stats"]["elapsed"] = round(time.perf_counter() - started, 2)
            payload["stats"]["cached"] = False
            payloads[tier] = payload

        # 6) 分档位落缓存。被限流或预算耗尽时都是「没查完」的残缺结果：
        #    哪一档都不能写，否则 2 小时 TTL 内桌面查询/离线导出会命中截断结果
        #    （v16 一次写五档，原本只挡了 blocked，预算用尽会让整座城缩水）。
        if not stats.get("blocked") and not stats.get("budget_exhausted"):
            for tier, payload in payloads.items():
                tier_key = f"v19|{city.name}|{origin_code}|{tier}|{travel_date}|{type_suffix}"
                self.cache.put_reach(tier_key, payload)
        await emit({"phase": "done", "done": total, "total": total, "message": "完成"})
        return payloads[max_minutes]

    # ---------------------------------------------------------------- #
    def _plan_transfers(
        self,
        city: City,
        found_all: dict[str, dict],
        travel_date: str,
        types: list[str],
        scan_minutes: int,
    ) -> list[dict]:
        """基于已缓存 OD 做一次中转估算（读缓存失败一律降级为空，不影响主流程）。"""
        memo: dict[str, list[tuple[Station, list[Train]]]] = {}

        def name_of(code: str) -> str:
            st = self.repo.get(code)
            return st.name if st else ""

        def get_routes(hub_station: Station) -> list[tuple[Station, list[Train]]]:
            if hub_station.code in memo:
                return memo[hub_station.code]
            hub_city = self.repo.city_of(hub_station)
            codes = [s.code for s in hub_city.stations] if hub_city else [hub_station.code]
            rows = self.cache.od_rows_from(
                codes,
                travel_date,
                max(self.settings.cache_reuse_days, TRANSFER_HUB_REUSE_DAYS),
            )
            grouped: dict[str, dict] = {}
            for _from, _to, payload, _src in rows:
                try:
                    trains = parse_result(payload)
                except Exception:  # noqa: BLE001 坏响应跳过，不连累估算
                    continue
                for t in trains:
                    if not t.is_hsr:
                        continue
                    frm = self.repo.get(t.from_code)
                    if frm is None or frm.city_norm != hub_station.city_norm:
                        continue
                    dst = self.repo.get(t.to_code)
                    if dst is None:
                        continue
                    grouped.setdefault(t.to_code, {"station": dst, "trains": []})["trains"].append(t)
            out: list[tuple[Station, list[Train]]] = []
            for item in grouped.values():
                seen: set[tuple] = set()
                uniq: list[Train] = []
                for t in item["trains"]:
                    k = (t.code, t.dep, t.from_code)
                    if k in seen:
                        continue
                    seen.add(k)
                    uniq.append(t)
                out.append((item["station"], uniq))
            memo[hub_station.code] = out
            return out

        try:
            return plan_transfers(
                direct_found=found_all,
                get_routes=get_routes,
                types=types,
                max_minutes=scan_minutes,
                origin_city_norm=city.short,
                name_of=name_of,
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("中转估算失败（不影响直达结果）：%s", exc)
            return []

    # ---------------------------------------------------------------- #
    @staticmethod
    def _hub_name_score(city: City):
        """按站名猜"像不像枢纽"，只作为趟数相同时的次序，不再单独决定选谁。"""

        short = city.short
        dir_rank = {"北": 0, "南": 1, "东": 2, "西": 3}

        def score(s: Station) -> tuple:
            for d, dr in dir_rank.items():
                if s.name == f"{short}{d}":
                    return (0, dr, len(s.name))
            if s.name == short:
                return (1, 0, len(s.name))
            if s.name.startswith(short):
                return (2, 0, len(s.name))
            return (3, 0, len(s.name))

        return score

    async def _probe_group(self, code: str, travel_date: str) -> tuple[Counter[str], bool]:
        """用一个站探测：返回「全城各站发车分布」和「是否被限流」。

        这个分布有两个用途：
          1. 选出全城发车最多的站当代表（谁多选谁）；
          2. 反过来验证入口是否真的触发了同城扩展 —— 分布里出现「别的同城站」
             说明扩展生效；只有它自己，说明这是个孤立站/死站。
        """
        share: Counter[str] = Counter()
        for hub in PROBE_HUBS:
            if hub == code:
                continue
            try:
                raw, _, _ = await self._get_od(code, hub, travel_date)
            except (UpstreamBlocked, BudgetExhausted):
                return share, True
            except Exception:  # noqa: BLE001 探测失败按没数据算，不影响主流程
                continue
            for t in parse_result(raw):
                if t.is_hsr:
                    share[t.from_code] += 1
        return share, False

    async def _pick_origin_stations(self, city: City, travel_date: str) -> list[Station]:
        """挑出发代表站：取「这座城市里发车最多」的那个站。

        为什么不是"哪个站能查到更多车次"：12306 会把出发站扩展成整座城市。
        实测石家庄北→北京西 返回 150 趟，其中 127 趟的出发站是石家庄站 ——
        换句话说，用次站查也是全城的结果，比"能查到多少"根本没意义。

        所以只查一次（用名字最像枢纽的站当锚点），然后按返回结果里的 from_code
        统计每个站真正发了多少趟高字头（X/G/T/K/D/C），谁多选谁。同一份响应内部比较，
        不受翻页截断影响，也不需要为每个站单独探测。

        探测结果按"该站全城发车趟数"缓存；口径变更时靠 probe_ver 让旧记录失效。
        """
        score = self._hub_name_score(city)
        ranked = sorted(city.stations, key=score)
        if not ranked:
            return []

        # 缓存优先：历史数据落在哪个站，就继续用哪个站。
        # 12306 按城市扩展，同一个城市任意站查出来的车次基本一样，
        # 但缓存键是从站编码拼的 —— 换站等于把已经抓过的几千条线路全部作废。
        # 实测贵阳北有 125 条数据，探测趟数只比贵阳东少 1（37 对 38），
        # 纯按趟数会选贵阳东，这一城的覆盖率直接变成 0。
        od_counts = self.cache.od_counts_from([st.code for st in city.stations])
        if any(od_counts.values()):
            scored = self._hub_name_score(city)
            cands = [
                (code, n)
                for code, n in od_counts.items()
                if n > 0 and self.repo.get(code) is not None
            ]
            if cands:
                # 数据量最多的优先；量相同时选名字更像主站的（北→南→东→西→城市名）
                cands.sort(key=lambda x: (-x[1], scored(self.repo.get(x[0]))))
                best = self.repo.get(cands[0][0])
                if best is not None:
                    return [best]

        # 1) 缓存命中：直接取趟数最多的（趟数为 0 的不参与）
        cached: dict[str, int] = {}
        for st in ranked:
            n = self.cache.get_probe_count(st.code, travel_date, self.settings.cache_reuse_days)
            if n is not None:
                cached[st.code] = n
        if cached:
            best_code = max(cached, key=lambda c: cached[c])
            if cached[best_code] > 0:
                best = self.repo.get(best_code)
                if best is not None:
                    return [best]

        # 离线（移动端静态导出）只能读缓存，不能联网探测，按站名兜底即可。
        # 这一句必须放在上面两条「缓存优先」之后：曾经写在最前面，导致抓取用
        # 重庆西（372 条缓存）、导出按站名选重庆北（74 条），整城大半线路离线
        # 未命中，5 小时只剩 63 站（实际 74 站）。
        if self.settings.offline:
            return ranked[:1]

        # 2) 未命中：任意一个站查出去都会展开成全城，所以只查一次。
        #    但「能展开」本身必须验证：蔺家楼/常庄/历城 这类不办客的死站查出去是 0 趟，
        #    一旦被当成入口，整座城市的所有方向都会静默变成不可达（不是变少，是归零）。
        #    所以按候选顺序逐个试，直到分布里出现「别的同城站」（证明扩展生效）。
        anchor: Station | None = None
        share: Counter[str] = Counter()
        for cand in ranked[:ANCHOR_TRIES]:
            got, blocked = await self._probe_group(cand.code, travel_date)
            anchor = cand
            share = got
            if blocked:
                break  # 被限流：别再烧请求，用已拿到的结果继续
            if not got:
                continue  # 这个入口查不出任何车，换下一个
            if len(city.stations) == 1:
                break  # 全城只有一个站，谈不上扩展
            if any(code != cand.code for code in got):
                break  # 出现了别的同城站 → 扩展生效，这个入口可用

        if not share:
            # 试完候选仍一无所获（整城没高铁或被限流）：退回名字最像枢纽的站，
            # 让主流程继续走，由后续的空结果判定这个方向不可达。
            return ranked[:1]

        for code, n in share.items():
            if self.repo.get(code) is not None:
                self.cache.put_probe(code, travel_date, n)

        best_code, best_n = share.most_common(1)[0]
        best = self.repo.get(best_code)
        # 兜底优先用刚验证过的 anchor（确认能查出车），而不是站名排序的第一个
        fallback = [anchor] if anchor is not None else ranked[:1]
        if best is None or best_n <= 0:
            return fallback
        # 只接受本城市的站，防止 12306 把邻市车站混进来
        if best.city_norm != city.short:
            return fallback
        return [best]

    def _build_pairs(self, city: City, origins: list[Station], max_minutes: int) -> list[tuple[Station, Station, float]]:
        """按「目的地城市」构造待查线路：一城一站。

        两个事实决定了这个设计：
          1. 12306 会把车站扩展成整座城市，查「深圳北→东莞东」返回的是
             深圳全城 ↔ 东莞全城的车次，所以一城一查就够；
          2. 但代表站必须是真有高铁的站 —— 拿「佛山站」（普速）去查，整座城市
             的高铁都会被漏掉。

        所以代表站的优先级是：**已确认真有高字头（X/G/T/K/D/C）停靠** > 站名像枢纽 > 距离最近。
        第一优先用的是我们自己攒下来的 station_hsr，比靠站名猜准得多。
        """
        cands = self.repo.candidates(
            city,
            max_minutes,
            self.settings.avg_speed_kmh,
            self.settings.distance_factor,
            None,  # 不截断候选池；请求预算由 max_pairs 兜底
        )
        non_hsr = self.cache.known_non_hsr()
        confirmed_hsr = self.cache.known_hsr()

        by_city: dict[str, list[tuple[Station, float]]] = defaultdict(list)
        for station, dist in cands:
            by_city[station.city_norm].append((station, dist))

        # 这个出发城市实际查过哪些目的地站 —— 命中它们就不用重新联网。
        # 逐个入口站取并集：现在虽然只选一个入口站（ORIGIN_STATION_LIMIT），
        # 但一旦放开多入口，只取 origins[0] 会漏掉另一部分已抓过的目的地，
        # 表现就是"换入口后整城重抓"。
        od_to: set[str] = set()
        for origin in origins:
            od_to |= self.cache.od_to_codes(origin.code)

        # 整座城市都确认没高铁，才剪掉。
        # 但只要这座城市在本出发站有缓存，就不能剪：缓存是"确实查到过车"的
        # 硬证据，比可能被误标的 negative 标记可靠得多。
        skipped = 0
        for name in list(by_city):
            if all(st.code in non_hsr for st, _ in by_city[name]) and not any(
                st.code in od_to for st, _ in by_city[name]
            ):
                by_city.pop(name)
                skipped += 1
        if skipped:
            log.info("按历史记录筛除 %d 个无高铁城市", skipped)

        def hub_rank(st: Station) -> int:
            for i, d in enumerate("北南东西"):
                if st.name == f"{st.city_norm}{d}":
                    return i
            if st.name == st.city_norm:
                return 4
            # 自治州 / 地区用全称做城市键（「大理白族」「恩施土家族苗族」），
            # 但主站叫「大理」「恩施」—— 只看全等匹配的话，主站会掉到最低档，
            # 然后被州里的乡镇站（比如「小湾东」，只有 2 趟车）抢走代表位，
            # 整个方向就被判成不可达。站名是城市键的前缀就按主站算。
            if len(st.name) >= 2 and st.city_norm.startswith(st.name):
                return 4
            return 9

        chosen: list[tuple[Station, float]] = []
        # 挑选规则一改，之前记住的代表站就不能再用了（否则会沿用错的那批）
        if self.cache.get_meta("rep_rule") != REP_RULE_VERSION:
            self.cache.clear_reps()
            # "无高铁"标记曾经被时长过滤误伤，一并清洗后重新学习
            cleaned = self.cache.clear_non_hsr()
            if cleaned:
                log.info("清理 %d 条历史误判的「无高铁」标记", cleaned)
            self.cache.set_meta("rep_rule", REP_RULE_VERSION)

        remembered = self.cache.get_reps()
        to_persist: dict[str, str] = {}

        for name, lst in by_city.items():
            # ① 缓存优先：目的地站用「这个出发城市查过的那个」，键一定命中。
            #    12306 会把到达站扩展成整城，选哪个站都不影响结果，
            #    但选错就要重抓一整城的线路（实测南京 111 个候选只命中 43 个）。
            cached_hit = [x for x in lst if x[0].code in od_to]
            # 这里刻意不看 non_hsr：有缓存说明这个站确实被查过，缓存里有没有
            # 高铁一看便知。用可能误标的负标记把它排除，会退回到没抓过的站，
            # 结果整座城市离线未命中（实测安顺西被误标后，安顺在 4h/5h 直接消失）。
            if cached_hit:
                picked = remembered.get(name)
                if picked and any(x[0].code == picked for x in cached_hit):
                    chosen.append(next(x for x in cached_hit if x[0].code == picked))
                else:
                    cached_hit.sort(key=lambda x: hub_rank(x[0]))
                    chosen.append(cached_hit[0])
                continue

            # 已经定过代表站的城市，只要那个站还在库里就继续用 —— 保持缓存键稳定。
            # 注意不能只在"本轮候选里"找：候选会按距离截断，站名掉出候选就换站，
            # 缓存键跟着变，前面抓的全白费。
            picked_code = remembered.get(name)
            # 代表站只要没被判定「无高铁」就继续用，保持缓存键稳定。
            # 这个判定必须可靠：早先按单站标记，把韶关东、漳州东这类普速站名
            # 误标成无高铁（12306 按城市扩展，查 A 站返回的可能是 B 站的车），
            # 一旦因误标换站，缓存键就漂移，前面抓的全对不上。
            # 修法在 _fetch_all：只有整座城市都没查到高铁时才标记。
            if picked_code and picked_code not in non_hsr:
                kept = [x for x in lst if x[0].code == picked_code]
                if kept:
                    chosen.append(kept[0])
                    continue
                st = self.repo.get(picked_code)
                if st is not None:
                    chosen.append(
                        (st, round(haversine_km(city.lng, city.lat, st.lng, st.lat), 1))
                    )
                    continue

            usable = [x for x in lst if x[0].code not in non_hsr] or lst
            usable.sort(
                key=lambda x: (
                    # 先看像不像枢纽：站名等于城市名或"城市+方位"的，通常是主站。
                    # 「已知有高铁」只用来做微调 —— 它会被城市扩展污染，
                    # 任何在结果里出现过的小站都会被记成"有高铁"，
                    # 让它优先会把代表站选成"双洋""大王滩"这种村级站。
                    hub_rank(x[0]),
                    0 if x[0].code in confirmed_hsr else 1,
                    x[1],
                )
            )
            chosen.append(usable[0])
            to_persist[name] = usable[0][0].code

        if to_persist:
            self.cache.set_reps(to_persist)
        chosen.sort(key=lambda x: x[1])

        pairs: list[tuple[Station, Station, float]] = []
        for station, dist in chosen:
            for origin in origins:
                if len(pairs) >= self.settings.max_pairs:
                    log.info("触及线路预算 %d，按距离截断", self.settings.max_pairs)
                    return pairs
                pairs.append((origin, station, dist))
        return pairs

    # ---------------------------------------------------------------- #
    def _empty_reuse_ttl(self, confirmations: int) -> int:
        """空响应复用的阶梯 TTL：1 次→first（4 天）、2 次→second（7 天）、3+→cap。"""
        cap = self.settings.empty_reuse_days
        if cap <= self.settings.cache_reuse_days:
            return 0
        if confirmations >= 3:
            return cap
        if confirmations == 2:
            return min(self.settings.empty_reuse_second_days, cap)
        return min(self.settings.empty_reuse_first_days, cap)

    async def _get_od(
        self,
        from_code: str,
        to_code: str,
        travel_date: str,
        probe_empty: bool = False,
    ) -> tuple[list[str], str | None, bool]:
        """取一对 OD 的时刻数据。

        返回 (原始响应, 参考日期, 是否走了缓存)。
        参考日期为 None 表示就是当天；否则说明借用了最近几天的时刻表。

        跨日复用的理由：时刻表一周都不会变，变的只是余票和折扣，
        而本产品判断的是"能不能到、要多久"。严格按日期取缓存的话，
        用户第二天打开就会全部失效、触发整城重抓 —— 又慢又必定撞风控。
        """
        exact = self.cache.get_od(from_code, to_code, travel_date)
        if exact:
            return exact[0], None, True

        nearby = self.cache.get_od_nearby(from_code, to_code, travel_date, self.settings.cache_reuse_days)
        if nearby:
            payload, source_date = nearby
            # 复验目标若最近缓存仍是空响应，需绕过常规复用重新联网；非空缓存照常复用。
            if not (probe_empty and not payload):
                return payload, source_date, True

        # 低产方向剪枝：确认无直达（空响应）的方向在阶梯窗口内复用，不重复发请求。
        # 只用空响应，且窗口内若存在非空历史（get_od_nearby_info 非空优先）就仍走联网。
        # 阶梯：首次确认 4 天 / 第二次 7 天 / 三次及以上 14 天；probe_empty 是抽样复验，
        # 即使仍在复用窗口内也强制联网重查。
        empty_days = self.settings.empty_reuse_days
        if empty_days > self.settings.cache_reuse_days and not probe_empty:
            info = self.cache.get_od_nearby_info(from_code, to_code, travel_date, empty_days)
            if info and not info[0]:
                payload, source_date, _fetched_at, confirmations, gap_days = info
                ttl = self._empty_reuse_ttl(confirmations)
                if gap_days <= ttl:
                    return payload, source_date, True

        # 交互查询兜底：过期但仍在 stale_fallback_days 内的旧时刻表先复用，标参考日期。
        # 不改变正常 7 天窗口的优先级；快照构建/导出把该值设 0（真未命中才重抓），
        # 避免新装桌面查「明天/元旦」时为几十上百对旧线路现场全城抓取（慢且易被封）。
        stale_days = self.settings.stale_fallback_days
        if stale_days > self.settings.cache_reuse_days:
            old = self.cache.get_od_nearby(from_code, to_code, travel_date, stale_days)
            if old:
                payload, source_date = old
                return payload, source_date, True

        if self.settings.offline:
            raise OfflineMiss(f"{from_code}->{to_code} 离线未命中")

        raw = await self.client.fetch_od(from_code, to_code, travel_date)
        self.cache.put_od(from_code, to_code, travel_date, raw)
        return raw, None, False

    async def _fetch_all(
        self,
        city: City,
        pairs: list[tuple[Station, Station, float]],
        travel_date: str,
        types: list[str],
        max_minutes: int,
        total: int,
        emit: Emit,
        progress_minutes: int | None = None,
        probe_targets: set[tuple[str, str]] | None = None,
    ) -> tuple[dict[str, dict], dict]:
        """抓取 pairs 的原始 OD 并归集到达站。

        max_minutes 是**扫描档位**（现在默认 300 = 5 小时）：返回的 found 保留
        0 < 分钟 <= max_minutes 的全部车次，供上层按档位派生。
        progress_minutes 只影响进度事件里回传的 partial 点：桌面端查 3 小时时，
        不应把 5 小时才到的站提前画到地图上。
        """
        found: dict[str, dict] = {}
        stats = {
            "queried": 0,
            "cache_hits": 0,
            "stale_hits": 0,
            "offline_miss": 0,
            "errors": 0,
            "empty": 0,
            "foreign": 0,
            "blocked": False,
            "budget_exhausted": False,
        }
        stale_dates: dict[str, int] = {}
        hsr_dest: set[str] = set()
        failed: set[str] = set()
        # 本次「真的联网取到过车次」的城市。负标记只能由新鲜数据得出：
        # 离线回放缓存不能当成新证据，空响应（这条 OD 没有直达车）更不能
        # 证明「这座城市没有高铁」—— 否则会把安顺西这类站标黑，
        # 代表站退化到从未抓过的关岭，整座城市静默归零。
        fetched_cities: set[str] = set()
        # 服务端会按城市扩展，返回的到达站可能超出粗筛半径，这里再按距离兜一次
        radius_km = (max_minutes / 60.0) * self.settings.avg_speed_kmh * self.settings.distance_factor * 1.15
        queue: asyncio.Queue = asyncio.Queue()
        for item in pairs:
            queue.put_nowait(item)
        lock = asyncio.Lock()
        stop = asyncio.Event()

        async def worker() -> None:
            while not stop.is_set():
                try:
                    origin, dest, dist = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                if stop.is_set():
                    return
                try:
                    # 只有复验目标才传额外关键字，保持旧测试/替身的三参签名兼容
                    od_kwargs = (
                        {"probe_empty": True}
                        if probe_targets and (origin.code, dest.code) in probe_targets
                        else {}
                    )
                    raw, source_date, from_cache = await self._get_od(
                        origin.code, dest.code, travel_date, **od_kwargs
                    )
                except (UpstreamBlocked, BudgetExhausted) as exc:
                    if isinstance(exc, BudgetExhausted):
                        stats["budget_exhausted"] = True
                        await emit({"phase": "budget", "message": "本轮抓取已到上限，先收工"})
                    else:
                        stats["blocked"] = True
                        await emit({"phase": "blocked", "message": "触发访问限制，已停止查询，展示已获取的结果"})
                    stop.set()
                    return
                except OfflineMiss:
                    # 离线且缓存没这份数据：不联网，记一笔，继续下一对
                    stats["offline_miss"] += 1
                    failed.add(dest.code)
                    raw, source_date, from_cache = [], None, True
                except Exception as exc:  # noqa: BLE001
                    stats["errors"] += 1
                    failed.add(dest.code)
                    log.warning("查询失败 %s->%s: %s", origin.code, dest.code, exc)
                    raw, source_date, from_cache = [], None, False

                async with lock:
                    stats["queried"] += 1
                    if from_cache:
                        stats["cache_hits"] += 1
                    parsed = parse_result(raw)
                    if source_date:
                        stats["stale_hits"] += 1
                        # 只有非空响应才把借用日期计入 reference_date：空响应（无直达车）
                        # 被低产剪枝按更长窗口复用时，不会影响用户看到的任何车次，
                        # 不能让几条旧日期的空响应把整座城的参考日期永久钉在旧日期上
                        # （厦门就是被 5 条空响应借 12-17 钉住，SLA 每轮都选它却只发 2 请求）。
                        if parsed:
                            stale_dates[source_date] = stale_dates.get(source_date, 0) + 1

                    # 只有联网取回、且确实含车次的响应才算「新鲜证据」，
                    # 供后面的负标记使用（离线回放、空响应一律不算）
                    if parsed and not from_cache:
                        fetched_cities.add(dest.city_norm)
                    # 先记下"这批数据里哪些站确实有高字头（X/G/T/K/D/C）停靠"——
                    # 判定有无高铁必须看原始数据，不能看时长过滤之后的结果。
                    # 否则深圳→龙岩（4 小时）在 3 小时查询里会被判成"无高铁"，
                    # 代表站一路退化到漳平这种小站。
                    for t in parsed:
                        if t.is_hsr:
                            hsr_dest.add(t.to_code)

                    trains = self._filter(parsed, types, max_minutes)
                    if trains:
                        # 一次查询返回的是"城市对"的车次，必须按每趟车真实的到达站归集
                        for t in trains:
                            # 防御性校验：城市扩展理论上只会返回出发城市内的车站，
                            # 但一旦 12306 改了扩展规则，混进来的异地车次会让"可达"变成假话
                            frm = self.repo.get(t.from_code)
                            if frm is None or frm.city_norm != city.short:
                                stats["foreign"] += 1
                                continue
                            dest_station = self.repo.get(t.to_code)
                            if dest_station is None:
                                continue
                            dist_km = round(haversine_km(city.lng, city.lat, dest_station.lng, dest_station.lat), 1)
                            if dist_km > radius_km:
                                continue
                            entry = found.setdefault(
                                t.to_code,
                                {"station": dest_station, "distance": dist_km, "trains": []},
                            )
                            entry["trains"].append(t)
                    elif not raw:
                        stats["empty"] += 1

                    done = stats["queried"]
                    # 在锁内拍一份快照：下面的进度事件要 await（不能持锁），
                    # 而其它 worker 可能同时往 found 里塞新站。直接遍历 found.values()
                    # 会撞上 "dictionary changed size during iteration"，把整次查询打断。
                    snapshot = list(found.values())
                # 第一条线路完成就回传一次：冷启动首查 4 条线路才出第一屏结果，
                # 用户要盯 20~40 秒的空地图；更早给出「已发现」能显著改善等待感
                if done == 1 or done % 4 == 0 or done == total:
                    # 边查边给：把当前已发现的站打成 partial 点回传。
                    # pairs 已按距离升序，found 自然由近到远累积，前端可"先近后远"地画。
                    shown = max_minutes if progress_minutes is None else progress_minutes
                    shown_radius = (
                        (shown / 60.0) * self.settings.avg_speed_kmh * self.settings.distance_factor * 1.15
                    )
                    partial: list[dict] = []
                    for entry in snapshot:
                        if entry["distance"] > shown_radius:
                            continue
                        trs = [t for t in entry["trains"] if t.minutes <= shown]
                        if not trs:
                            continue
                        st = entry["station"]
                        best = min(trs, key=lambda t: t.minutes)
                        prices = []
                        for t in trs:
                            c = t.cheapest()
                            if c and c.get("price"):
                                prices.append(c["price"])
                        partial.append(
                            {
                                "name": st.name,
                                "place": st.county or st.city,
                                "city": st.city,
                                "province": st.province,
                                "lng": st.lng,
                                "lat": st.lat,
                                "minutes": best.minutes,
                                "price": round(min(prices), 1) if prices else None,
                                "trains": len(trs),
                                "first_dep": min(t.dep for t in trs),
                                "last_dep": max(t.dep for t in trs),
                            }
                        )
                    await emit(
                        {
                            "phase": "querying",
                            "done": done,
                            "total": total,
                            "found": len(partial),
                            "points": partial,
                            "message": f"已扫描 {done}/{total} 条线路，发现 {len(partial)} 个可达车站",
                        }
                    )

        # 心跳：限速器每 25 次会主动休息 25 秒，那段时间没有任何进度事件，
        # 用户会以为卡死在 80~90%。这里在进度停滞时补一条说明，把"为什么慢"讲清楚。
        async def heartbeat() -> None:
            # 用当前进度初始化：若写死 -1，第一次比较会误判为"有进展"，
            # 心跳被推迟一整个周期（实测会让 3 秒级的卡顿完全无反馈）
            last_done = stats["queried"]
            while not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), timeout=2.5)
                    return  # stop 已置位，收工
                except asyncio.TimeoutError:
                    pass
                cur = stats["queried"]
                if cur == last_done:
                    lim = self.client.limiter.state()
                    if lim["pausing"]:
                        msg = f"为避免触发访问限制，主动休息 {lim['pause_left']:.0f} 秒（已查 {cur}/{total}）"
                    else:
                        msg = f"仍在等待 12306 响应…（已查 {cur}/{total}）"
                    await emit({"phase": "tick", "done": cur, "total": total, "message": msg})
                last_done = cur

        workers = [asyncio.create_task(worker()) for _ in range(max(4, self.settings.max_concurrency * 2))]
        beat = asyncio.create_task(heartbeat())
        try:
            await asyncio.gather(*workers, return_exceptions=True)
        finally:
            stop.set()
            beat.cancel()

        # 沉淀"有无高铁"的结论，供下一次搜索剪枝；查询失败的站不参与判定
        if hsr_dest:
            self.cache.mark_hsr(sorted(hsr_dest), True)
        # 只有「整座城市都没查到高铁」才标记。12306 会把到达站扩展成整城，
        # 查 A 站返回的可能全是 B 站的车次 —— 「A 没出现在 hsr_dest 里」
        # 只说明它不是实际到达站，不代表它没有高铁。按单站标记会误杀普速站名
        # （实测 827 条标记里 42% 是错的），进而导致代表站漂移、缓存键失效。
        hsr_cities = {st.city_norm for st in (self.repo.get(c) for c in hsr_dest) if st is not None}
        non_hsr = [
            d.code
            for _, d, _ in pairs
            if d.code not in hsr_dest
            and d.code not in failed
            # 必须真的联网取到过这座城市的车次，才谈得上「它没有高铁」
            and d.city_norm in fetched_cities
            and d.city_norm not in hsr_cities
        ]
        if non_hsr and not stats["blocked"] and not stats["budget_exhausted"]:
            self.cache.mark_hsr(non_hsr[:2000], False)

        if stale_dates:
            # 借用的是哪一天的时刻表，如实告诉用户，别让人以为是当天数据
            stats["reference_date"] = max(stale_dates, key=lambda k: stale_dates[k])
        return found, stats

    def _derive_found(self, found: dict[str, dict], max_minutes: int) -> dict[str, dict]:
        """从最高档扫描结果里按分钟截取出某一档的可达站。

        同一批原始车次按 `0 < 分钟 <= 档位` 重新截断，并套用该档的距离半径。
        等价于独立按该档抓取（甚至更完整：5 小时候选池里近郊快车不会因为
        候选半径按城市距离粗算而被漏掉），且天然保证「能到的站更长档位还在」。
        """
        radius_km = (max_minutes / 60.0) * self.settings.avg_speed_kmh * self.settings.distance_factor * 1.15
        out: dict[str, dict] = {}
        for code, item in found.items():
            if item["distance"] > radius_km:
                continue
            trains = [t for t in item["trains"] if 0 < t.minutes <= max_minutes]
            if not trains:
                continue
            out[code] = {
                "station": item["station"],
                "distance": item["distance"],
                "trains": trains,
            }
        return out

    def _filter(self, trains: list[Train], types: list[str], max_minutes: int) -> list[Train]:
        return [t for t in trains if t.code[:1] in types and 0 < t.minutes <= max_minutes]

    # ---------------------------------------------------------------- #
    def _aggregate(
        self,
        city: City,
        max_minutes: int,
        travel_date: str,
        types: list[str],
        found: dict[str, dict],
        stats: dict,
        origins: list[Station],
    ) -> dict:
        stations_out: list[dict] = []
        points: list[dict] = []
        # 实际出发站统计：我们只拿一个代表站去查，但 12306 会按城市返回，
        # 结果里其实混着同城其它站的车次（深圳北/深圳/福田…）。只显示"1"会让人
        # 误以为漏查了，这里按真实车次来源统计。
        dep_counter: Counter[str] = Counter()

        for code, item in found.items():
            st: Station = item["station"]
            all_trains: list[Train] = item["trains"]
            for t in all_trains:
                if t.from_code:
                    dep_counter[t.from_code] += 1
            # 最低票价要覆盖全部车次，不能只看最快的几趟
            priced_all = [(t, t.cheapest()) for t in all_trains]
            priced_all = [(t, p) for t, p in priced_all if p]
            min_price = round(min((p["price"] for _, p in priced_all), default=0), 1) if priced_all else None

            # 展示列表 = 最快的几趟 + 最便宜的那趟，保证卡片上的价格能在详情里对上
            fastest = sorted(all_trains, key=lambda t: t.minutes)[: MAX_TRAINS_PER_STATION - 1]
            chosen_trains = list(fastest)
            if priced_all:
                cheapest_train = min(priced_all, key=lambda x: x[1]["price"])[0]
                if all(cheapest_train.code != t.code or cheapest_train.dep != t.dep for t in chosen_trains):
                    chosen_trains.append(cheapest_train)
            trains = sorted(chosen_trains, key=lambda t: t.minutes)
            best = trains[0]
            prices = [p for _, p in priced_all]
            discounts = [p["discount"] for p in prices if p.get("discount") and p["discount"] < 1]
            entry = {
                "station": st.name,
                "code": st.code,
                "city": st.city,
                "county": st.county,
                "province": st.province,
                "lng": st.lng,
                "lat": st.lat,
                "precision": st.precision,
                "minutes": best.minutes,
                "distance": item["distance"],
                "price": min_price,
                "discount": round(min(discounts), 2) if discounts else None,
                "train_count": len(item["trains"]),
                "first_dep": min(t.dep for t in all_trains),
                "last_dep": max(t.dep for t in all_trains),
                "trains": [
                    {
                        "code": t.code,
                        "from": (self.repo.get(t.from_code).name if self.repo.get(t.from_code) else ""),
                        "dep": t.dep,
                        "arr": t.arr,
                        "minutes": t.minutes,
                        "price": (t.cheapest() or {}).get("price"),
                        "seats": t.seats,
                    }
                    for t in trains
                ],
            }
            stations_out.append(entry)
            points.append(
                {
                    "name": st.name,
                    "place": st.county or st.city,
                    "city": st.city,
                    "province": st.province,
                    "lng": st.lng,
                    "lat": st.lat,
                    "minutes": best.minutes,
                    "price": min_price,
                    "trains": len(item["trains"]),
                    "first_dep": min(t.dep for t in all_trains),
                    "last_dep": max(t.dep for t in all_trains),
                }
            )

        stations_out.sort(key=lambda s: s["minutes"])
        points.sort(key=lambda p: p["minutes"])

        # 等时圈：基于真实可达车站做网格化包络（含出发城市本身，0 分钟）
        iso_points = [(city.lng, city.lat, 0.0)] + [(p["lng"], p["lat"], float(p["minutes"])) for p in points]
        iso_bands = [b for b in (60, 120, 180, 240) if b <= max_minutes]
        if not iso_bands and points:
            iso_bands = [max(30, max_minutes)]
        isochrones = [
            {"minutes": b, "rings": rings}
            for b, rings in sorted(compute_isochrones(iso_points, iso_bands).items())
        ]

        # 省 -> 市 -> 区县
        tree: dict[str, dict[str, dict[str, list[dict]]]] = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
        for s in stations_out:
            tree[s["province"] or "其他"][s["city"]][s["county"] or s["city"]].append(s)

        groups = []
        for prov in sorted(tree.keys()):
            city_nodes = []
            for cname in sorted(tree[prov].keys()):
                counties = []
                for county, sts in sorted(tree[prov][cname].items()):
                    counties.append(
                        {
                            "county": county,
                            "minutes": min(x["minutes"] for x in sts),
                            "price": min([x["price"] for x in sts if x["price"]] or [None]) if any(x["price"] for x in sts) else None,
                            "stations": sts,
                        }
                    )
                counties.sort(key=lambda c: c["minutes"])
                city_nodes.append(
                    {
                        "city": cname,
                        "minutes": min(c["minutes"] for c in counties),
                        "station_count": sum(len(c["stations"]) for c in counties),
                        "counties": counties,
                    }
                )
            city_nodes.sort(key=lambda c: c["minutes"])
            groups.append({"province": prov, "cities": city_nodes})

        return {
            "query": {
                "origin": city.name,
                "origin_center": [city.lng, city.lat],
                "origin_stations": [o.name for o in origins],
                "departures": [
                    {"name": (self.repo.get(code).name if self.repo.get(code) else code), "trains": n}
                    for code, n in dep_counter.most_common(12)
                ],
                "max_minutes": max_minutes,
                "date": travel_date,
                "train_types": types,
                "fetched_at": datetime.now().isoformat(timespec="seconds"),
                # 时刻表借用了哪一天的数据（跨日复用），为空表示就是当天的
                "reference_date": stats.get("reference_date"),
            },
            "stats": {
                **stats,
                "station_count": len(stations_out),
                "city_count": sum(len(g["cities"]) for g in groups),
                "county_count": sum(len(c["counties"]) for g in groups for c in g["cities"]),
            },
            "groups": groups,
            "points": points,
            "isochrones": isochrones,
        }


def _merge_trains(old: list[Train], new: list[Train]) -> list[Train]:
    seen = {(t.code, t.dep) for t in old}
    merged = list(old)
    for t in new:
        if (t.code, t.dep) not in seen:
            merged.append(t)
            seen.add((t.code, t.dep))
    return merged
