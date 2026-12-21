"""12306 余票响应解析器。

设计要点：
  * 所有字段下标集中在一个 SCHEMA 里 —— 历史上这些下标漂移过一次（折扣串从 54 移到 34），
    集中管理才能在漂移时一处修复。
  * 解析前做结构自检，不符就抛 UpstreamChanged，绝不静默产出空结果。
  * 纯函数、无 IO，便于用真实响应 fixture 做回归测试。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.core.errors import UpstreamChanged

# 当前接口（2026-12 实测）返回 59 个字段
SCHEMA = {
    "secret": 0,
    "train_no": 2,
    "code": 3,
    "from_code": 6,
    "to_code": 7,
    "dep": 8,
    "arr": 9,
    "duration": 10,
    "can_buy": 11,
    "swz_left": 32,
    "zy_left": 31,
    "ze_left": 30,
    "yz_left": 29,
    "yw_left": 28,
    "rw_left": 23,
    "wz_left": 26,
    "yp_ex": 34,
    "seat_types": 35,
    "prices": 39,
}
EXPECTED_FIELDS = 59
TOLERATED_FIELDS = (55, 70)  # 允许的字段数区间，超出则判定结构变更

# 席别代码 -> 中文名
SEAT_NAMES = {
    "9": "商务座",
    "P": "特等座",
    "M": "一等座",
    "D": "优选一等座",
    "O": "二等座",
    "1": "硬座",
    "2": "软座",
    "3": "硬卧",
    "4": "软卧",
    "6": "高级软卧",
    "W": "无座",
}
# 高铁/动车车次前缀（2026 版《列车车次编排规定》，第二批 2026-12-28 生效）：
#   X = >350 km/h（预留，未来 CR450）、G = 350、T = 300、K = 200–250（均为高速动车组），
#   D = 动力集中动车组（≤200）、C = 城际动车组（≤200，局管内）。
# 刻意不纳入 S（市郊 160 通勤）：当前版本不收录，以后也不加入。
HSR_PREFIX = ("X", "G", "T", "K", "D", "C")
# 默认查询/导出车种（顺序固定为速度从高到低；车种缓存键后缀按此顺序拼接）
DEFAULT_TRAIN_TYPES = list(HSR_PREFIX)


@dataclass
class Train:
    code: str
    train_no: str
    from_code: str
    to_code: str
    dep: str
    arr: str
    minutes: int
    seats: dict[str, dict] = field(default_factory=dict)
    # seats: {"二等座": {"price": 96.0, "left": "有", "discount": 0.95}}

    @property
    def is_hsr(self) -> bool:
        return self.code[:1] in HSR_PREFIX

    def cheapest(self) -> dict | None:
        priced = [v for k, v in self.seats.items() if v.get("price")]
        if not priced:
            return None
        return min(priced, key=lambda s: s["price"])

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "dep": self.dep,
            "arr": self.arr,
            "minutes": self.minutes,
            "seats": self.seats,
            "is_hsr": self.is_hsr,
        }


def parse_duration(text: str) -> int:
    """'11:28' -> 688 分钟。"""
    try:
        h, m = text.split(":")
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        return 0


def parse_prices(raw: str) -> dict[str, float]:
    """解析 yp_info_new：每 10 字符一段 = 席别码(1) + 票价分(6) + 附加(3)。"""
    out: dict[str, float] = {}
    if not raw:
        return out
    for i in range(0, len(raw) - 9, 10):
        seg = raw[i : i + 10]
        seat = seg[0]
        digits = seg[1:7]
        if not digits.isdigit():
            continue
        price = int(digits) / 100
        if price <= 0:
            continue
        name = SEAT_NAMES.get(seat)
        if not name:
            continue
        # 同一席别出现多次时取最低（通常是折后价）
        if name not in out or price < out[name]:
            out[name] = price
    return out


def parse_discounts(raw: str) -> dict[str, float]:
    """解析 yp_ex：形如 '90M0O0D0W0'，每两位 = 席别码 + 折扣标记。

    标记为 '0' 表示无折扣；非 '0' 时表示该席别有浮动票价（折扣幅度需二次查询确认）。
    这里只负责标记"是否可能打折"，不臆造具体折扣率。
    """
    out: dict[str, float] = {}
    if not raw or len(raw) % 2 != 0:
        return out
    for i in range(0, len(raw), 2):
        seat, flag = raw[i], raw[i + 1]
        name = SEAT_NAMES.get(seat)
        if not name:
            continue
        if flag != "0":
            out[name] = 1.0  # 占位，具体折扣待明细接口确认
    return out


def parse_result(raw_items: list[str]) -> list[Train]:
    if not raw_items:
        return []

    sample = raw_items[0].split("|")
    if not (TOLERATED_FIELDS[0] <= len(sample) <= TOLERATED_FIELDS[1]):
        raise UpstreamChanged(
            f"12306 响应字段数为 {len(sample)}，期望约 {EXPECTED_FIELDS}",
            extra={"fields": len(sample)},
        )

    trains: list[Train] = []
    for item in raw_items:
        f = item.split("|")
        if len(f) < 40:
            continue
        code = f[SCHEMA["code"]]
        if not code:
            continue
        prices = parse_prices(f[SCHEMA["prices"]])
        discounts = parse_discounts(f[SCHEMA["yp_ex"]])
        seats: dict[str, dict] = {}
        for seat_name, price in prices.items():
            seats[seat_name] = {
                "price": round(price, 1),
                "discount": discounts.get(seat_name),
            }
        # 余票状态（二等/一等/商务）
        for seat_name, idx in (("商务座", "swz_left"), ("一等座", "zy_left"), ("二等座", "ze_left")):
            left = f[SCHEMA[idx]].strip()
            if left:
                seats.setdefault(seat_name, {"price": None, "discount": None})
                seats[seat_name]["left"] = left

        trains.append(
            Train(
                code=code,
                train_no=f[SCHEMA["train_no"]],
                from_code=f[SCHEMA["from_code"]],
                to_code=f[SCHEMA["to_code"]],
                dep=f[SCHEMA["dep"]],
                arr=f[SCHEMA["arr"]],
                minutes=parse_duration(f[SCHEMA["duration"]]),
                seats=seats,
            )
        )
    return trains


def summarize(trains: list[Train], max_minutes: int) -> dict | None:
    """对一批车次做聚合：最短历时、最低价、最优折扣、车次数。"""
    hsr = [t for t in trains if t.is_hsr and 0 < t.minutes <= max_minutes]
    if not hsr:
        return None
    hsr.sort(key=lambda t: t.minutes)
    best_time = hsr[0]
    priced = [(t, t.cheapest()) for t in hsr]
    priced = [(t, s) for t, s in priced if s]
    best_price = min(((t, s) for t, s in priced), key=lambda x: x[1]["price"]) if priced else None
    discounted = [s for _, s in priced if s.get("discount") not in (None, 1.0)]
    return {
        "min_minutes": best_time.minutes,
        "min_price": best_price[1]["price"] if best_price else None,
        "min_price_train": best_price[0].code if best_price else None,
        "best_discount": min(discounted, key=lambda s: s["discount"])["discount"] if discounted else None,
        "train_count": len(hsr),
        "first_dep": min(t.dep for t in hsr),
        "last_dep": max(t.dep for t in hsr),
    }
