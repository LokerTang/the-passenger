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
from collections import defaultdict
from datetime import date as date_cls, datetime, timedelta
from typing import Awaitable, Callable

from app.core.config import Settings
from app.core.errors import BadRequest, BudgetExhausted, UpstreamBlocked
from app.crawler.client import TwelveClient
from app.crawler.parser import Train, parse_result
from app.repos.cache_repo import CacheRepo
from app.repos.station_repo import City, Station, StationRepo, haversine_km

log = logging.getLogger(__name__)

Emit = Callable[[dict], Awaitable[None]]

# 用于探测"这个站有没有高铁"的远端枢纽：北京西、上海虹桥、广州南
PROBE_HUBS = ("BXP", "AOH", "IZQ")
ORIGIN_STATION_LIMIT = 1
PROBE_STATION_LIMIT = 4
MAX_TRAINS_PER_STATION = 6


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
        types = [t.upper() for t in (train_types or ["G", "D", "C"]) if t.upper() in ("G", "D", "C")]
        if not types:
            raise BadRequest("车种只能是 G/D/C 的组合")
        if max_minutes < 30 or max_minutes > self.settings.max_minutes_limit:
            raise BadRequest(f"时长阈值需在 30–{self.settings.max_minutes_limit} 分钟之间")

        city = self.repo.resolve_city(origin)
        # 聚合口径一改就必须升版本号，否则用户会继续命中旧口径的缓存结果
        cache_key = f"v3|{city.name}|{max_minutes}|{travel_date}|{''.join(types)}"

        if not force_refresh:
            hit = self.cache.get_reach(cache_key, self.settings.cache_ttl_minutes * 60)
            if hit:
                # 注意：这里不能用 done —— done 是"任务终结"相位，前端收到就会关闭流，
                # 结果事件反而收不到了。
                await emit({"phase": "cache", "done": 1, "total": 1, "message": "命中本地缓存"})
                hit["stats"]["cached"] = True
                hit["stats"]["elapsed"] = round(time.perf_counter() - started, 2)
                return hit

        # 1) 确定出发车站
        await emit({"phase": "origin", "done": 0, "total": 1, "message": f"正在确认 {city.name} 的高铁站"})
        origins = await self._pick_origin_stations(city, travel_date)
        if not origins:
            raise BadRequest(f"{city.name} 暂未探测到高铁站，请换一个出发城市")

        # 2) 地理粗筛
        pairs = self._build_pairs(city, origins, max_minutes)
        total = len(pairs)
        await emit(
            {
                "phase": "querying",
                "done": 0,
                "total": total,
                "message": f"{len(origins)} 个出发站，{total} 组线路待查",
            }
        )

        # 3) 并发抓取
        found, stats = await self._fetch_all(city, pairs, travel_date, types, max_minutes, total, emit)

        # 4) 聚合
        payload = self._aggregate(city, max_minutes, travel_date, types, found, stats, origins)
        payload["stats"]["elapsed"] = round(time.perf_counter() - started, 2)
        payload["stats"]["cached"] = False

        if not stats.get("blocked"):
            self.cache.put_reach(cache_key, payload)
        await emit({"phase": "done", "done": total, "total": total, "message": "完成"})
        return payload

    # ---------------------------------------------------------------- #
    async def _pick_origin_stations(self, city: City, travel_date: str) -> list[Station]:
        """通过"发一趟远途车试试"来判定哪些站真的有高铁/动车，避免把 13 个站全查一遍。"""

        def score(s: Station) -> tuple:
            short = city.short
            dir_rank = {"北": 0, "南": 1, "东": 2, "西": 3}
            for d, dr in dir_rank.items():
                if s.name == f"{short}{d}":
                    return (0, dr, len(s.name))
            if s.name == short:
                return (1, 0, len(s.name))
            if s.name.startswith(short):
                return (2, 0, len(s.name))
            return (3, 0, len(s.name))

        ranked = sorted(city.stations, key=score)[:PROBE_STATION_LIMIT]
        confirmed: list[Station] = []
        blocked = False

        for st in ranked:
            cached = self.cache.get_probe(st.code, travel_date)
            if cached is None:
                cached = False
                for hub in PROBE_HUBS:
                    if hub == st.code:
                        continue
                    try:
                        raw = await self._get_od(st.code, hub, travel_date)
                    except (UpstreamBlocked, BudgetExhausted):
                        # 探测阶段就被限流/超预算：不再硬试，直接用现有排名继续（可能返回部分结果）
                        blocked = True
                        break
                    except Exception:  # noqa: BLE001 探测失败按"无高铁"处理，不影响主流程
                        continue
                    if any(t.is_hsr for t in parse_result(raw)):
                        cached = True
                        break
                if not blocked:
                    self.cache.put_probe(st.code, travel_date, cached)
            if cached:
                confirmed.append(st)
            if blocked or len(confirmed) >= ORIGIN_STATION_LIMIT:
                break

        if not confirmed:
            # 一个都没确认（含探测被限流）时，退回最像枢纽的那个站，保证查询还能进行
            confirmed = ranked[:1]
        return confirmed

    def _build_pairs(self, city: City, origins: list[Station], max_minutes: int) -> list[tuple[Station, Station, float]]:
        """按「目的地城市」构造待查线路：一城一站。

        两个事实决定了这个设计：
          1. 12306 会把车站扩展成整座城市，查「深圳北→东莞东」返回的是
             深圳全城 ↔ 东莞全城的车次，所以一城一查就够；
          2. 但代表站必须是真有高铁的站 —— 拿「佛山站」（普速）去查，整座城市
             的高铁都会被漏掉。

        所以代表站的优先级是：**已确认真有 G/D/C 停靠** > 站名像枢纽 > 距离最近。
        第一优先用的是我们自己攒下来的 station_hsr，比靠站名猜准得多。
        """
        cands = self.repo.candidates(
            city,
            max_minutes,
            self.settings.avg_speed_kmh,
            self.settings.distance_factor,
            self.settings.max_candidates,
        )
        non_hsr = self.cache.known_non_hsr()
        confirmed_hsr = self.cache.known_hsr()

        by_city: dict[str, list[tuple[Station, float]]] = defaultdict(list)
        for station, dist in cands:
            by_city[station.city_norm].append((station, dist))

        # 整座城市都确认没高铁，才剪掉
        skipped = 0
        for name in list(by_city):
            if all(st.code in non_hsr for st, _ in by_city[name]):
                by_city.pop(name)
                skipped += 1
        if skipped:
            log.info("按历史记录筛除 %d 个无高铁城市", skipped)

        def hub_rank(st: Station) -> int:
            for i, d in enumerate("北南东西"):
                if st.name == f"{st.city_norm}{d}":
                    return i
            return 4 if st.name == st.city_norm else 9

        chosen: list[tuple[Station, float]] = []
        for _, lst in by_city.items():
            # 已知无高铁的站不再当代表，但城市本身保留（下一轮会换下一个站去试）
            usable = [x for x in lst if x[0].code not in non_hsr] or lst
            usable.sort(
                key=lambda x: (
                    0 if x[0].code in confirmed_hsr else 1,
                    hub_rank(x[0]),
                    x[1],
                )
            )
            chosen.append(usable[0])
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
    async def _get_od(self, from_code: str, to_code: str, travel_date: str) -> list[str]:
        cached = self.cache.get_od(from_code, to_code, travel_date)
        # 时刻表当天有效：同日缓存直接复用
        if cached and time.time() - cached[1] < 12 * 3600:
            return cached[0]
        raw = await self.client.fetch_od(from_code, to_code, travel_date)
        self.cache.put_od(from_code, to_code, travel_date, raw)
        return raw

    async def _fetch_all(
        self,
        city: City,
        pairs: list[tuple[Station, Station, float]],
        travel_date: str,
        types: list[str],
        max_minutes: int,
        total: int,
        emit: Emit,
    ) -> tuple[dict[str, dict], dict]:
        found: dict[str, dict] = {}
        stats = {
            "queried": 0,
            "cache_hits": 0,
            "errors": 0,
            "empty": 0,
            "foreign": 0,
            "blocked": False,
            "budget_exhausted": False,
        }
        failed: set[str] = set()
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
                from_cache = self.cache.get_od(origin.code, dest.code, travel_date) is not None
                try:
                    raw = await self._get_od(origin.code, dest.code, travel_date)
                except (UpstreamBlocked, BudgetExhausted) as exc:
                    if isinstance(exc, BudgetExhausted):
                        stats["budget_exhausted"] = True
                        await emit({"phase": "budget", "message": "本轮抓取已到上限，先收工"})
                    else:
                        stats["blocked"] = True
                        await emit({"phase": "blocked", "message": "触发访问限制，已停止查询，展示已获取的结果"})
                    stop.set()
                    return
                except Exception as exc:  # noqa: BLE001
                    stats["errors"] += 1
                    failed.add(dest.code)
                    log.warning("查询失败 %s->%s: %s", origin.code, dest.code, exc)
                    raw = []

                async with lock:
                    stats["queried"] += 1
                    if from_cache:
                        stats["cache_hits"] += 1
                    trains = self._filter(parse_result(raw), types, max_minutes)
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
                if done % 8 == 0 or done == total:
                    await emit(
                        {
                            "phase": "querying",
                            "done": done,
                            "total": total,
                            "found": len(found),
                            "message": f"已扫描 {done}/{total} 条线路，发现 {len(found)} 个可达车站",
                        }
                    )

        workers = [asyncio.create_task(worker()) for _ in range(max(4, self.settings.max_concurrency * 2))]
        await asyncio.gather(*workers, return_exceptions=True)

        # 沉淀"有无高铁"的结论，供下一次搜索剪枝；查询失败的站不参与判定
        hsr_codes = list(found.keys())
        if hsr_codes:
            self.cache.mark_hsr(hsr_codes, True)
        non_hsr = [d.code for _, d, _ in pairs if d.code not in found and d.code not in failed]
        if non_hsr and not stats["blocked"] and not stats["budget_exhausted"]:
            self.cache.mark_hsr(non_hsr[:2000], False)
        return found, stats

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

        for code, item in found.items():
            st: Station = item["station"]
            all_trains: list[Train] = item["trains"]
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
                }
            )

        stations_out.sort(key=lambda s: s["minutes"])
        points.sort(key=lambda p: p["minutes"])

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
                "max_minutes": max_minutes,
                "date": travel_date,
                "train_types": types,
                "fetched_at": datetime.now().isoformat(timespec="seconds"),
            },
            "stats": {
                **stats,
                "station_count": len(stations_out),
                "city_count": sum(len(g["cities"]) for g in groups),
                "county_count": sum(len(c["counties"]) for g in groups for c in g["cities"]),
            },
            "groups": groups,
            "points": points,
        }


def _merge_trains(old: list[Train], new: list[Train]) -> list[Train]:
    seen = {(t.code, t.dep) for t in old}
    merged = list(old)
    for t in new:
        if (t.code, t.dep) not in seen:
            merged.append(t)
            seen.add((t.code, t.dep))
    return merged
