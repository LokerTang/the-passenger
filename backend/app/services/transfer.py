"""一次中转估算：直达缺失时，用已缓存的 OD 凑出「A → 枢纽 → C」候选。

纯函数（只吃 `Train` / `Station` 对象和回调），不碰数据库、不发请求：
  * 可用于桌面实时查询（读本地 od_cache，不增加抓取量）；
  * 也可用于导出离线静态包（与桌面同口径）。

口径（每条都必须满足，宁可少给也不给错）：
  1. 两段都只坐高速字头 X/G/T/K/D/C（受用户车种选择约束，不含 S 市郊），每段时长 > 0；
  2. 换乘留白：同站换乘 20 分钟，同城异站 60 分钟（12306 不保跨站衔接）；
  3. 总时长 = 第一段 + 等车 + 第二段，且 <= 该档上限；
  4. 终点城市在该档没有**直达**车次时才给中转（直达优先，避免自相矛盾）；
  5. 输出明确标 `estimated: True` —— 两段车次分别来自两份缓存时刻表，
     衔接只做了时间算术，未校验售票/同站台/当日余票。
"""

from __future__ import annotations

from typing import Callable, Iterable

from app.crawler.parser import Train

MIN_SAME_STATION_MIN = 20
MIN_CROSS_STATION_MIN = 60
DEFAULT_MAX_HUBS = 10
DEFAULT_MAX_CANDIDATES = 240

NameOf = Callable[[str], str]


def _clock(hhmm: str) -> int | None:
    """'08:05' → 485；格式不对返回 None。"""
    try:
        h, m = str(hhmm).split(":")
        hh, mm = int(h), int(m)
        if 0 <= hh <= 47 and 0 <= mm < 60:
            return hh * 60 + mm
    except (ValueError, AttributeError):
        pass
    return None


def _arr_abs(train: Train) -> int | None:
    """到达时刻的绝对分钟（支持跨零点：22:10 发、01:20 到 → 25:20）。"""
    dep = _clock(train.dep)
    arr = _clock(train.arr)
    if dep is None or arr is None:
        return None
    if arr < dep:
        arr += 1440
    return arr


def _compress(trains: Iterable[Train], by: str) -> list[Train]:
    """按某个时钟量去重，只留对该量最优的一趟。

    A→B 段看「到达时刻」（同到点留历时最短），B→C 段看「发车时刻」
    （同发点留历时最短）。这样 50 趟 × 50 趟不会变成 2500 次组合。
    """
    best: dict[int, Train] = {}
    for t in trains:
        if by == "arr":
            key = _arr_abs(t)
        else:
            key = _clock(t.dep)
        if key is None:
            continue
        cur = best.get(key)
        if cur is None or t.minutes < cur.minutes:
            best[key] = t
    return [best[k] for k in sorted(best)]


def _hsr_ok(t: Train, types: set[str]) -> bool:
    return bool(t.code) and t.code[:1] in types and t.is_hsr and t.minutes > 0


def plan_transfers(
    *,
    direct_found: dict[str, dict],
    get_routes: Callable[[object], list[tuple[object, list[Train]]]],
    types: Iterable[str],
    max_minutes: int,
    origin_city_norm: str,
    name_of: NameOf | None = None,
    max_hubs: int = DEFAULT_MAX_HUBS,
    max_candidates: int = DEFAULT_MAX_CANDIDATES,
) -> list[dict]:
    """返回按总时长升序的候选（每个目的地城市一条最优方案）。

    `direct_found` 是 `_fetch_all` 的 scan 级结果：station_code -> {"station", "trains"}。
    终点不做「是否直达」过滤（那是分档位的事，由调用方在每档里再裁一次）。
    """
    type_set = {str(t).upper() for t in types}
    name_of = name_of or (lambda code: code)

    if max_minutes <= 0:
        return []

    # 1) 枢纽候选：按城市分组，挑该城最快到达的那个站
    hubs: dict[str, dict] = {}
    for code, item in direct_found.items():
        st = item.get("station")
        if st is None or st.city_norm == origin_city_norm:
            continue
        trs = [t for t in item.get("trains", []) if _hsr_ok(t, type_set) and t.minutes <= max_minutes]
        trs = [t for t in trs if t.arr and _arr_abs(t) is not None]
        if not trs:
            continue
        best = min(trs, key=lambda t: t.minutes)
        cur = hubs.get(st.city_norm)
        if cur is None or best.minutes < cur["best"].minutes:
            hubs[st.city_norm] = {"station": st, "trains": trs, "best": best}

    hub_list = sorted(hubs.values(), key=lambda h: h["best"].minutes)
    # 枢纽自己都只剩不到半段的时间，不可能再接第二段
    hub_list = [
        h
        for h in hub_list
        if h["best"].minutes <= max_minutes - MIN_SAME_STATION_MIN - 10
    ][:max_hubs]
    if not hub_list:
        return []

    out: dict[str, dict] = {}  # dest city_norm -> best plan

    for hub in hub_list:
        hub_st = hub["station"]
        t1_list = _compress(
            [t for t in hub["trains"] if t.minutes <= max_minutes], "arr"
        )
        if not t1_list:
            continue
        routes = get_routes(hub_st) or []
        for dest_st, raw_trains in routes:
            if dest_st is None:
                continue
            if dest_st.city_norm == origin_city_norm or dest_st.city_norm == hub_st.city_norm:
                continue
            t2_all = [
                t
                for t in raw_trains
                if _hsr_ok(t, type_set)
                and t.minutes <= max_minutes
                and t.arr
                and _arr_abs(t) is not None
                and t.dep
                and _clock(t.dep) is not None
            ]
            if not t2_all:
                continue
            t2_list = _compress(t2_all, "dep")

            best_plan: dict | None = None
            for t1 in t1_list:
                arr1 = _arr_abs(t1)
                if arr1 is None:
                    continue
                for t2 in t2_list:
                    dep2 = _clock(t2.dep)
                    if dep2 is None:
                        continue
                    buffer = (
                        MIN_SAME_STATION_MIN
                        if t2.from_code == hub_st.code
                        else MIN_CROSS_STATION_MIN
                    )
                    # 等车分钟：同一天内下一次发车，不够换乘留白就顺延到次日
                    wait = (dep2 - (arr1 % 1440)) % 1440
                    if wait < buffer:
                        wait += 1440
                    total = t1.minutes + wait + t2.minutes
                    if total > max_minutes:
                        continue
                    if best_plan is None or (total, wait) < (
                        best_plan["minutes"],
                        best_plan["wait"],
                    ):
                        best_plan = {
                            "station": dest_st.name,
                            "code": dest_st.code,
                            "city": dest_st.city,
                            "county": dest_st.county or dest_st.city,
                            "province": dest_st.province,
                            "lng": dest_st.lng,
                            "lat": dest_st.lat,
                            "minutes": total,
                            "wait": wait,
                            "hub": hub_st.city,
                            "hub_station": hub_st.name,
                            "city_norm": dest_st.city_norm,
                            "estimated": True,
                            "legs": [
                                {
                                    "code": t1.code,
                                    "from": name_of(t1.from_code),
                                    "to": hub_st.name,
                                    "dep": t1.dep,
                                    "arr": t1.arr,
                                    "minutes": t1.minutes,
                                },
                                {
                                    "code": t2.code,
                                    "from": name_of(t2.from_code),
                                    "to": dest_st.name,
                                    "dep": t2.dep,
                                    "arr": t2.arr,
                                    "minutes": t2.minutes,
                                },
                            ],
                        }
            if best_plan is None:
                continue
            # 两段票价都拿得到才给合计价；任一缺失就留空，不拿单段价冒充总价
            p1 = t1_price = None
            for t in t1_list:
                if t.code == best_plan["legs"][0]["code"] and t.dep == best_plan["legs"][0]["dep"]:
                    c = t.cheapest()
                    t1_price = c.get("price") if c else None
                    break
            for t in t2_list:
                if t.code == best_plan["legs"][1]["code"] and t.dep == best_plan["legs"][1]["dep"]:
                    c = t.cheapest()
                    p1 = c.get("price") if c else None
                    break
            best_plan["price"] = (
                round(t1_price + p1, 1) if t1_price and p1 else None
            )

            cur = out.get(dest_st.city_norm)
            if cur is None or best_plan["minutes"] < cur["minutes"]:
                out[dest_st.city_norm] = best_plan

    plans = sorted(out.values(), key=lambda p: (p["minutes"], p["city"], p["station"]))
    return plans[:max_candidates]


def transfer_for_tier(plans: list[dict], tier_minutes: int, direct_city_norms: set[str], limit: int = 30) -> list[dict]:
    """按档位裁剪：只留总时长 <= 档位、且终点在该档没有直达的城市。"""
    picked = []
    for p in plans:
        if p["minutes"] > tier_minutes:
            continue
        if p["city_norm"] in direct_city_norms:
            continue
        item = {k: v for k, v in p.items() if k != "city_norm"}
        picked.append(item)
        if len(picked) >= limit:
            break
    return picked
