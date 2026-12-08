"""构建车站主数据集（一次性离线构建，产物进仓库）。

输入
  1. 12306 车站字典 station_name.js（含电报码、所属地级市）
  2. 阿里 DataV 全国行政区划（省 -> 市 -> 区县，含中心点坐标）

输出
  backend/data/stations.csv          车站主数据（运行时唯一依赖）
  backend/data/regions.json          行政区划树（距离粗筛、地图展示用）
  frontend/public/maps/china.json    简化后的全国地图（ECharts 用）

用法
  python backend/scripts/build_station_dataset.py [--offline]
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
REGION_DIR = RAW_DIR / "regions"
DATA_DIR = ROOT / "data"
MAP_DIR = ROOT.parent / "frontend" / "public" / "maps"

STATION_URL = "https://kyfw.12306.cn/otn/resources/js/framework/station_name.js?station_version=1.9053"
REGION_URL = "https://geo.datav.aliyun.com/areas_v3/bound/{adcode}_full.json"
CHINA_MAP_URL = "https://cdn.jsdelivr.net/npm/echarts@4.9.0/map/json/china.json"

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36"


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def http_get(url: str, retries: int = 3, timeout: int = 30) -> bytes:
    last: Exception | None = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.8 * (i + 1))
    raise RuntimeError(f"请求失败 {url}: {last}")


def cached_fetch(url: str, path: Path, offline: bool) -> bytes:
    if path.exists():
        return path.read_bytes()
    if offline:
        raise RuntimeError(f"离线模式下缺少缓存文件：{path}")
    data = http_get(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    time.sleep(0.12)  # 对 CDN 客气一点
    return data


# --------------------------------------------------------------------------- #
# 1. 车站字典
# --------------------------------------------------------------------------- #
@dataclass
class Station:
    name: str
    code: str
    city: str
    city_code: str
    pinyin: str


def load_stations(offline: bool) -> list[Station]:
    raw = cached_fetch(STATION_URL, RAW_DIR / "station_name.js", offline).decode("utf-8")
    body = raw.split("=", 1)[1].strip().rstrip(";").strip().strip("'")
    out: list[Station] = []
    for item in body.split("@"):
        item = item.strip()
        if not item:
            continue
        f = item.split("|")
        if len(f) < 8:
            continue
        name, code, city = f[1].strip(), f[2].strip(), f[7].strip()
        if not code or not name or not city:
            continue
        out.append(Station(name=name, code=code, city=city, city_code=f[6].strip(), pinyin=f[3].strip()))
    return out


# --------------------------------------------------------------------------- #
# 2. 行政区划
# --------------------------------------------------------------------------- #
@dataclass
class Region:
    adcode: int
    name: str
    level: str
    center: tuple[float, float] | None
    children: list["Region"] = field(default_factory=list)


def fetch_region(adcode: int, offline: bool) -> list[Region]:
    path = REGION_DIR / f"{adcode}.json"
    try:
        raw = cached_fetch(REGION_URL.format(adcode=adcode), path, offline)
    except RuntimeError:
        return []
    if not raw.strip():
        return []
    try:
        doc = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError:
        return []
    result: list[Region] = []
    for feat in doc.get("features", []):
        p = feat.get("properties", {})
        center = p.get("center") or p.get("centroid")
        raw_code = str(p.get("adcode") or "0")
        # 「南海诸岛」等要素的 adcode 形如 100000_JD，不是有效行政区
        if not raw_code.isdigit():
            continue
        result.append(
            Region(
                adcode=int(raw_code),
                name=(p.get("name") or "").strip(),
                level=p.get("level") or "",
                center=(float(center[0]), float(center[1])) if center else None,
            )
        )
    return result


def build_region_tree(offline: bool) -> list[Region]:
    provinces = fetch_region(100000, offline)
    for prov in provinces:
        children = fetch_region(prov.adcode, offline)
        prov.children = children
        for city in children:
            # 直辖市 / 省直辖县级市：children 可能直接是 district，也可能是空
            if city.level != "city":
                continue
            subs = fetch_region(city.adcode, offline)
            city.children = subs
    return provinces


# --------------------------------------------------------------------------- #
# 3. 名称归一与匹配
# --------------------------------------------------------------------------- #
CITY_SUFFIX = ("市", "特别行政区", "自治州", "地区", "盟")
DIST_SUFFIX = ("自治县", "自治旗", "林区", "特区", "新区", "县", "区", "市", "旗")
STATION_SUFFIX = ("东西南北中", "东", "南", "西", "北", "中")


def norm_city(name: str) -> str:
    n = name.strip()
    for suf in CITY_SUFFIX:
        if n.endswith(suf) and len(n) > len(suf):
            n = n[: -len(suf)]
            break
    return n


ETHNIC = (
    "蒙古", "回", "藏", "维吾尔", "苗", "彝", "壮", "布依", "朝鲜", "满", "侗", "瑶", "白",
    "土家", "哈尼", "哈萨克", "傣", "黎", "傈僳", "佤", "畲", "高山", "拉祜", "水", "东乡",
    "纳西", "景颇", "柯尔克孜", "土", "达斡尔", "仫佬", "羌", "布朗", "撒拉", "毛南", "仡佬",
    "锡伯", "阿昌", "普米", "塔吉克", "怒", "乌孜别克", "俄罗斯", "鄂温克", "德昂", "保安",
    "裕固", "京", "塔塔尔", "独龙", "鄂伦春", "赫哲", "门巴", "珞巴", "基诺",
)


def norm_dist(name: str) -> str:
    """归一化区县名：剥掉行政后缀与民族限定词。

    彭水苗族土家族自治县 -> 彭水 ；门源回族自治县 -> 门源 ；昆山市 -> 昆山
    """
    n = name.strip()
    for suf in DIST_SUFFIX:
        if n.endswith(suf) and len(n) > len(suf):
            n = n[: -len(suf)]
            break
    for _ in range(3):
        if len(n) <= 2:
            break
        for eth in sorted(ETHNIC, key=len, reverse=True):
            token = eth + "族"
            if n.endswith(token) and len(n) - len(token) >= 1:
                n = n[: -len(token)]
                break
        else:
            break
    return n


def station_base(name: str) -> str:
    """去掉站名的方向后缀：昆山南 -> 昆山，绩溪北 -> 绩溪，北京南 -> 北京。"""
    n = name.strip()
    if n.endswith("站"):
        n = n[:-1]
    # 允许连续剥离两次（如「XX东南」极少见，但存在「XX新城」这类要保留）
    for _ in range(2):
        if n and n[-1] in "东南西北中" and len(n) >= 3:
            n = n[:-1]
        else:
            break
    return n


def match_city(station_city: str, cities: list[Region]) -> Region | None:
    target = station_city.strip()
    target_norm = norm_city(target)
    scored: list[tuple[int, Region]] = []
    for c in cities:
        cnorm = norm_city(c.name)
        if c.name == target or cnorm == target_norm:
            scored.append((100, c))
        elif cnorm.startswith(target_norm) or target_norm.startswith(cnorm):
            scored.append((70, c))
        elif target_norm in c.name:
            scored.append((50, c))
        elif len(target_norm) >= 2 and c.name.startswith(target_norm[:2]):
            # 「海北州」这类简写：取前两字做前缀匹配
            scored.append((40, c))
    if not scored:
        return None
    scored.sort(key=lambda x: -x[0])
    return scored[0][1]


def match_district(station_name: str, city: Region) -> Region | None:
    base = station_base(station_name)
    if not base:
        return None
    best: tuple[int, Region] | None = None
    for d in city.children:
        dnorm = norm_dist(d.name)
        if not dnorm:
            continue
        score = 0
        if dnorm == base:
            score = 100
        elif base.startswith(dnorm) and len(dnorm) >= 2:
            score = 85
        elif dnorm.startswith(base) and len(base) >= 2:
            score = 80
        if score and (best is None or score > best[0]):
            best = (score, d)
    return best[1] if best else None


def load_overrides() -> dict[str, tuple[str, str]]:
    """人工修正表：站名 -> (区县名, 备注)。用于名称无法自动对齐的站。"""
    path = DATA_DIR / "overrides.csv"
    if not path.exists():
        return {}
    out: dict[str, tuple[str, str]] = {}
    with path.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            name = (row.get("station") or "").strip()
            county = (row.get("county") or "").strip()
            if name and county:
                out[name] = (county, (row.get("note") or "").strip())
    return out


# --------------------------------------------------------------------------- #
# 4. 主流程
# --------------------------------------------------------------------------- #
def haversine(lng1: float, lat1: float, lng2: float, lat2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def build_indices(provinces: list[Region]):
    """返回 (地级市列表, adcode->(省,市), 区县名->(区县,市,省))。

    12306 的「所属城市」字段并不总是地级市：对县级市会直接给县级市名
    （如 博乐、崇仁、长寿），所以必须再准备一层区县索引做回落。
    """
    cities: list[Region] = []
    city_index: dict[int, tuple[Region, Region]] = {}
    district_index: dict[str, tuple[Region, Region, Region]] = {}
    aggregated: set[int] = set()

    for p in provinces:
        has_city = any(c.level == "city" for c in p.children)
        if not has_city:
            # 直辖市 / 特别行政区：省即市，下辖直接是区
            synth = Region(adcode=p.adcode, name=p.name, level="city", center=p.center, children=p.children)
            cities.append(synth)
            city_index[synth.adcode] = (p, synth)
            for d in p.children:
                district_index.setdefault(norm_dist(d.name), (d, synth, p))
            continue

        for c in p.children:
            if c.level != "city":
                continue
            if "直辖县级" in c.name:
                # 「省直辖县级行政区划」这类聚合节点：下辖县级市各自独立成市
                aggregated.add(c.adcode)
                for d in c.children:
                    district_index.setdefault(norm_dist(d.name), (d, c, p))
                continue
            cities.append(c)
            city_index[c.adcode] = (p, c)
            for d in c.children:
                district_index.setdefault(norm_dist(d.name), (d, c, p))

    return cities, city_index, district_index, aggregated


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="只用本地缓存，不联网")
    args = ap.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REGION_DIR.mkdir(parents=True, exist_ok=True)
    MAP_DIR.mkdir(parents=True, exist_ok=True)

    print("[1/5] 读取 12306 车站字典 ...")
    stations = load_stations(args.offline)
    print(f"      车站 {len(stations)} 个")

    print("[2/5] 构建行政区划树（首次约需拉取 400 个文件，之后走缓存）...")
    provinces = build_region_tree(args.offline)
    cities, city_index, district_index, aggregated = build_indices(provinces)
    print(f"      省级 {len(provinces)}，地级 {len(cities)}，区县索引 {len(district_index)}")

    print("[3/5] 车站 -> 省/市/区县 名称匹配 ...")
    overrides = load_overrides()
    rows: list[dict] = []
    unmatched: list[str] = []
    # 车站码 -> (锚点坐标, 允许偏离半径)。后面用真实站址精修时拿它做校验。
    region_anchor: dict[str, tuple[tuple[float, float], float]] = {}
    county_hit = 0

    for st in stations:
        province: Region | None = None
        city: Region | None = None
        district: Region | None = None
        county = ""

        matched_city = match_city(st.city, cities)
        if matched_city is not None:
            city = matched_city
            province, _ = city_index.get(city.adcode, (None, city))
            district = match_district(st.name, city)
            county = district.name if district else ""
        else:
            # 回落：12306 对县级市会直接给县名（博乐、崇仁、长寿、阿克陶…）
            hit = district_index.get(norm_dist(st.city))
            if hit is None:
                unmatched.append(f"{st.name}({st.city})")
                continue
            district_hit, parent_city, province = hit
            city = parent_city
            district = match_district(st.name, parent_city) or district_hit
            county = district.name if district else ""
            if parent_city.adcode in aggregated:
                # 省直辖县级市：自身即作为「市」，不套「省直辖县级行政区划」这层壳
                city = Region(
                    adcode=district_hit.adcode,
                    name=district_hit.name,
                    level="city",
                    center=district_hit.center,
                    children=[district_hit],
                )
                county = ""

        if st.name in overrides:
            county, _ = overrides[st.name]
            district = None
            for d in city.children or []:
                if d.name == county:
                    district = d
                    break

        if county:
            county_hit += 1
        lng = lat = ""
        precision = ""
        if district is not None and district.center:
            lng, lat = f"{district.center[0]:.6f}", f"{district.center[1]:.6f}"
            precision = "county"
            region_anchor[st.code] = ((district.center[0], district.center[1]), 120.0)
        elif city.center:
            lng, lat = f"{city.center[0]:.6f}", f"{city.center[1]:.6f}"
            precision = "city"
            region_anchor[st.code] = ((city.center[0], city.center[1]), 300.0)
        rows.append(
            {
                "code": st.code,
                "name": st.name,
                "city": city.name,
                "city_norm": norm_city(city.name),
                "province": province.name if province else "",
                "county": county,
                "lng": lng,
                "lat": lat,
                "geo_precision": precision,
                "city_adcode": city.adcode,
                "pinyin": st.pinyin,
            }
        )

    print(f"      匹配成功 {len(rows)}，区县命中 {county_hit}（{county_hit / max(len(rows), 1):.1%}）")
    if unmatched:
        print(f"      无法归属国内行政区（多为境外站）{len(unmatched)} 个，例如：{unmatched[:8]}")

    print("[3.5/5] 用真实站址坐标精修 ...")
    # station_geo.json 是"站名 -> [lng, lat]"的对照表（源自公开的全国车站坐标数据）。
    # 区县/城市中心对大城市里的一堆站（北京北/北京南/北京站…）会挤在同一个点，
    # 用真实站址替换后，等时圈和散点才各就各位。
    #
    # 但这张表是按**站名**匹配的，全国重名站极多（东升、先锋、兴安、绥阳…），
    # 查回来的可能是几千公里外同名的那一个。曾经就有 200 个站因此落到别的省份，
    # 把距离粗筛彻底带偏（昆明 3 小时圈里冒出哈尔滨、徐州）。所以替换前必须校验：
    # 落在「区县中心 120km」或（没有区县时）「城市中心 300km」之外的一律拒绝，
    # 保留原有的区县/城市中心。阈值取宽，是因为敦煌、满洲里、漠河这类站本来就离
    # 市區很远 —— 用区县中心当锚点能把它们和真正串位的站区分开。
    geo_path = DATA_DIR / "station_geo.json"
    refined = 0
    rejected: list[str] = []

    # 省 -> 该省所有中心点（地级市 + 区县），用于「本省距离」校验。
    # 阈值 140km：香樟路（自称湖南，坐标在武汉，离湖南最近中心 147km）会被拦，
    # 而石梯（四川达州真站，离最近中心 127km）这类真·偏远站会保留。
    prov_centers: dict[str, list[tuple[float, float]]] = {}
    for p in provinces:
        pts: list[tuple[float, float]] = []
        for c in p.children or []:
            if c.center:
                pts.append((c.center[0], c.center[1]))
            for d in c.children or []:
                if d.center:
                    pts.append((d.center[0], d.center[1]))
        prov_centers[p.name] = pts

    def _min_dist_in_province(prov: str, lng: float, lat: float) -> float:
        best = float("inf")
        for plng, plat in prov_centers.get(prov, ()):
            d = haversine(lng, lat, plng, plat)
            if d < best:
                best = d
        return best

    if geo_path.exists():
        station_geo = json.loads(geo_path.read_text(encoding="utf-8"))
        for row in rows:
            coord = station_geo.get(row["name"])
            if not coord or len(coord) != 2:
                continue
            anchor = region_anchor.get(row["code"])
            if anchor is not None:
                d = haversine(coord[0], coord[1], anchor[0][0], anchor[0][1])
                if d > anchor[1]:
                    rejected.append(f"{row['name']}({row['city']},偏{d:.0f}km)")
                    continue
            # 第二道：离「本省任何中心」都超过 140km，说明坐标落到了别的省，
            # 属于同名站串位（如香樟路：自称长沙，坐标却在武汉）。
            own_prov = row.get("province") or ""
            if own_prov and prov_centers.get(own_prov):
                dp = _min_dist_in_province(own_prov, coord[0], coord[1])
                if dp > 140.0:
                    rejected.append(f"{row['name']}({row['city']},跨省{dp:.0f}km)")
                    continue
            row["lng"] = f"{coord[0]:.6f}"
            row["lat"] = f"{coord[1]:.6f}"
            row["geo_precision"] = "station"
            refined += 1
        print(f"      真实坐标命中 {refined}/{len(rows)}（其余回落到区县/城市中心）")
        if rejected:
            print(f"      按站名校验后拒绝 {len(rejected)} 个（疑似同名站串位），例如：{rejected[:5]}")
    else:
        print("      未找到 station_geo.json，全部用区县/城市中心")

    print("[4/5] 写出 stations.csv / regions.json ...")
    csv_path = DATA_DIR / "stations.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    regions_payload = []
    for p in provinces:
        regions_payload.append(
            {
                "adcode": p.adcode,
                "name": p.name,
                "center": p.center,
                "cities": [
                    {
                        "adcode": c.adcode,
                        "name": c.name,
                        "center": c.center,
                        "counties": [
                            {"adcode": d.adcode, "name": d.name, "center": d.center}
                            for d in c.children
                            if d.level == "district"
                        ],
                    }
                    for c in p.children
                    if c.level in ("city", "district")
                ],
            }
        )
    (DATA_DIR / "regions.json").write_text(
        json.dumps(regions_payload, ensure_ascii=False), encoding="utf-8"
    )

    print("[5/5] 准备全国地图底图 ...")
    # 底图用 ECharts 官方 china.json：体积小（约 60KB）、省级轮廓规范，
    # 比从 DataV 的省级要素自行裁剪更可靠。
    raw_map = cached_fetch(CHINA_MAP_URL, RAW_DIR / "china_map.json", args.offline)
    out_map = MAP_DIR / "china.json"
    out_map.write_bytes(raw_map)
    print(f"      地图 {out_map.stat().st_size / 1024:.0f} KB")

    print("\n完成。")
    print(f"  {csv_path}  ({csv_path.stat().st_size / 1024:.0f} KB, {len(rows)} 行)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
