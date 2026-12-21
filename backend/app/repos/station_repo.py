"""车站仓储：加载 stations.csv，提供城市检索与"按时长换算半径"的候选站筛选。

运行期只做一次内存加载 + 纯算术，不涉及任何 HTTP。
"""

from __future__ import annotations

import csv
import json
import logging
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.core.errors import DatasetError, NotFound

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Station:
    code: str
    name: str
    city: str
    city_norm: str
    province: str
    county: str
    lng: float
    lat: float
    precision: str
    city_adcode: int
    pinyin: str

    @property
    def place(self) -> str:
        """展示用归属：优先区县，退回城市。"""
        return self.county or self.city


@dataclass(frozen=True)
class City:
    name: str
    province: str
    adcode: int
    lng: float
    lat: float
    stations: tuple[Station, ...]

    @property
    def short(self) -> str:
        """去掉「市/地区/自治州」后缀的短名，用于拼「XX北」这类枢纽站名。"""
        return _norm_city(self.name)

    @property
    def hsr_hint(self) -> int:
        return len(self.stations)


def _norm_city(name: str) -> str:
    for suf in ("市", "特别行政区", "自治州", "地区", "盟"):
        if name.endswith(suf) and len(name) > len(suf):
            return name[: -len(suf)]
    return name


def haversine_km(lng1: float, lat1: float, lng2: float, lat2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


class StationRepo:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self._stations: list[Station] = []
        self._by_city: dict[str, City] = {}
        self._by_code: dict[str, Station] = {}
        self._load()

    # ---------------------------------------------------------------- #
    def _load(self) -> None:
        csv_path = self.data_dir / "stations.csv"
        regions_path = self.data_dir / "regions.json"
        if not csv_path.exists():
            raise DatasetError(f"缺少 {csv_path}")

        centers: dict[int, tuple[float, float]] = {}
        prov_of: dict[int, str] = {}
        if regions_path.exists():
            for prov in json.loads(regions_path.read_text(encoding="utf-8")):
                for city in prov.get("cities", []):
                    c = city.get("center")
                    if c and len(c) == 2:
                        centers[city["adcode"]] = (float(c[0]), float(c[1]))
                        prov_of[city["adcode"]] = prov.get("name", "")

        rows: list[Station] = []
        with csv_path.open(encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                try:
                    lng = float(r["lng"]) if r["lng"] else 0.0
                    lat = float(r["lat"]) if r["lat"] else 0.0
                except ValueError:
                    lng = lat = 0.0
                if not lng or not lat:
                    continue
                rows.append(
                    Station(
                        code=r["code"],
                        name=r["name"],
                        city=r["city"],
                        city_norm=r.get("city_norm") or _norm_city(r["city"]),
                        province=r.get("province", ""),
                        county=r.get("county", ""),
                        lng=lng,
                        lat=lat,
                        precision=r.get("geo_precision", ""),
                        city_adcode=int(r.get("city_adcode") or 0),
                        pinyin=r.get("pinyin", ""),
                    )
                )

        grouped: dict[str, list[Station]] = {}
        for s in rows:
            grouped.setdefault(s.city_norm, []).append(s)
            self._by_code[s.code] = s

        for norm, stations in grouped.items():
            first = stations[0]
            center = centers.get(first.city_adcode) or (first.lng, first.lat)
            self._by_city[norm] = City(
                name=first.city,
                province=first.province or prov_of.get(first.city_adcode, ""),
                adcode=first.city_adcode,
                lng=center[0],
                lat=center[1],
                stations=tuple(sorted(stations, key=lambda s: s.name)),
            )

        self._stations = rows
        log.info("车站数据集加载完成：%d 站 / %d 城", len(rows), len(self._by_city))

    # ---------------------------------------------------------------- #
    @property
    def size(self) -> int:
        return len(self._stations)

    def all_cities(self) -> list[City]:
        return sorted(self._by_city.values(), key=lambda c: (-len(c.stations), c.name))

    def search_cities(self, query: str, limit: int = 12) -> list[City]:
        q = query.strip().lower()
        if not q:
            return []
        hits: list[tuple[int, City]] = []
        for norm, city in self._by_city.items():
            score = 0
            if norm == q or city.name == query:
                score = 100
            elif norm.startswith(q):
                score = 80
            elif q in norm:
                score = 60
            elif any(s.pinyin.startswith(q) for s in city.stations):
                score = 40
            elif any(q in s.name for s in city.stations):
                score = 50
            if score:
                hits.append((score + min(len(city.stations), 10), city))
        hits.sort(key=lambda x: (x[0], x[1].name), reverse=True)
        return [c for _, c in hits[:limit]]

    def resolve_city(self, query: str) -> City:
        """把用户输入解析成城市：先按城市名，再按车站名反查。"""
        q = query.strip()
        if not q:
            raise NotFound("出发地不能为空")
        # 1) 直接命中城市
        hits = self.search_cities(q, limit=1)
        if hits:
            return hits[0]
        # 2) 按车站名反查
        for s in self._stations:
            if s.name == q or s.name == q.rstrip("站"):
                city = self._by_city.get(s.city_norm)
                if city:
                    return city
        raise NotFound(f"没有找到「{q}」这个城市或车站", extra={"query": q})

    # ---------------------------------------------------------------- #
    def candidates(
        self,
        origin: City,
        max_minutes: int,
        avg_speed_kmh: float,
        distance_factor: float,
        limit: int | None = None,
    ) -> list[tuple[Station, float]]:
        """按"高铁可达半径"筛选候选站，按直线距离升序返回。

        注意：这里只是"少发请求"的粗筛，因子宁松勿紧 —— 漏掉一个能到的县，
        比多发 20 个请求严重得多。

        `limit` 传 None 表示不截断：候选站会先按城市聚合成「一城一站」，
        真正的请求预算由 max_pairs 兜底。之前默认截断到 600 会静默丢掉城市
        （济南 5 小时实际可达 233 城，被砍到只剩 62 城）。
        """
        radius_km = (max_minutes / 60.0) * avg_speed_kmh * distance_factor
        origin_codes = {s.code for s in origin.stations}
        result: list[tuple[Station, float]] = []
        for s in self._stations:
            if s.code in origin_codes:
                continue
            d = haversine_km(origin.lng, origin.lat, s.lng, s.lat)
            if d <= radius_km:
                result.append((s, round(d, 1)))
        result.sort(key=lambda x: x[1])
        if limit is not None and len(result) > limit:
            log.warning("候选站 %d 个超过上限 %d，按距离截断", len(result), limit)
            result = result[:limit]
        return result

    def get(self, code: str) -> Station | None:
        return self._by_code.get(code)

    def city_by_norm(self, city_norm: str) -> City | None:
        return self._by_city.get(city_norm)

    def city_of(self, station: Station) -> City | None:
        return self._by_city.get(station.city_norm)


@lru_cache(maxsize=4)
def _repo_singleton(data_dir: str) -> StationRepo:
    return StationRepo(Path(data_dir))


def get_station_repo(data_dir: Path) -> StationRepo:
    return _repo_singleton(str(data_dir))
