"""一次中转估算（纯函数）：时间算术、换乘留白、分档裁剪。"""

from __future__ import annotations

from app.crawler.parser import Train
from app.repos.station_repo import Station
from app.services.transfer import plan_transfers, transfer_for_tier


def _st(code: str, name: str, city: str, city_norm: str, county: str = "") -> Station:
    return Station(
        code=code,
        name=name,
        city=city,
        city_norm=city_norm,
        province="测试省",
        county=county or city_norm,
        lng=113.0,
        lat=23.0,
        precision="station",
        city_adcode=1,
        pinyin="",
    )


def _tr(code: str, frm: str, to: str, dep: str, arr: str, minutes: int, price: float | None = 100.0) -> Train:
    return Train(
        code=code,
        train_no=f"{code}-01",
        from_code=frm,
        to_code=to,
        dep=dep,
        arr=arr,
        minutes=minutes,
        seats={"二等座": {"price": price, "discount": None}} if price is not None else {},
    )


SZ = _st("SZQ", "深圳北", "深圳市", "深圳", "龙华区")
GZ = _st("IZQ", "广州南", "广州市", "广州", "番禺区")
GZ_ST = _st("GZQ", "广州站", "广州市", "广州", "越秀区")
GL = _st("GLZ", "桂林北", "桂林市", "桂林", "叠彩区")


def _found():
    return {
        GZ.code: {
            "station": GZ,
            "distance": 100.0,
            "trains": [_tr("G1", "SZQ", "IZQ", "08:00", "08:30", 30, 75.0)],
        }
    }


def _routes(dest=GL, trains=None):
    def get_routes(_hub):
        return [(dest, trains or [_tr("G2", "IZQ", "GLZ", "09:10", "11:10", 120, 150.0)])]

    return get_routes


def _names():
    return {
        "SZQ": "深圳北",
        "IZQ": "广州南",
        "GZQ": "广州站",
        "GLZ": "桂林北",
    }


def test_basic_plan_and_price():
    plans = plan_transfers(
        direct_found=_found(),
        get_routes=_routes(),
        types=["G", "D", "C"],
        max_minutes=300,
        origin_city_norm="深圳",
        name_of=lambda c: _names().get(c, c),
    )
    assert len(plans) == 1
    p = plans[0]
    assert p["city"] == "桂林市" and p["station"] == "桂林北"
    assert p["minutes"] == 30 + 40 + 120, f"总时长应为两段 + 等车 40 分：{p}"
    assert p["wait"] == 40
    assert p["price"] == 225.0, "两段票价齐全才给合计"
    assert p["estimated"] is True
    assert [leg["code"] for leg in p["legs"]] == ["G1", "G2"]
    assert p["legs"][0]["from"] == "深圳北" and p["legs"][1]["to"] == "桂林北"


def test_cross_station_needs_longer_buffer():
    # 同城异站（广州南 → 广州站）：只留 25 分钟不够，顺延到次日 → 超过上限
    tight = _routes(trains=[_tr("G2", "GZQ", "GLZ", "08:55", "10:55", 120)])
    plans = plan_transfers(
        direct_found=_found(), get_routes=tight, types=["G"], max_minutes=300,
        origin_city_norm="深圳",
    )
    assert plans == [], "异站换乘只留 25 分钟不能成行"

    ok = _routes(trains=[_tr("G2", "GZQ", "GLZ", "09:40", "11:40", 120)])
    plans = plan_transfers(
        direct_found=_found(), get_routes=ok, types=["G"], max_minutes=300,
        origin_city_norm="深圳",
    )
    assert len(plans) == 1 and plans[0]["wait"] == 70


def test_only_hsr_and_selected_types():
    # 同一线路有未选中的车种（K）应被过滤；只选 G 时 D 也不能用
    trains = [
        _tr("K1", "IZQ", "GLZ", "08:50", "12:00", 190),
        _tr("D1", "IZQ", "GLZ", "08:50", "11:00", 130),
    ]
    assert plan_transfers(
        direct_found=_found(), get_routes=_routes(trains=trains), types=["G"],
        max_minutes=300, origin_city_norm="深圳",
    ) == []
    # 两段都必须符合车种选择：G+D 时 D1 可用，未选中的 K1 被排除
    plans = plan_transfers(
        direct_found=_found(), get_routes=_routes(trains=trains), types=["G", "D"],
        max_minutes=300, origin_city_norm="深圳",
    )
    assert len(plans) == 1 and plans[0]["legs"][1]["code"] == "D1"
    # 只选 D 时第一段 G1 不合法 → 没有方案（不能拿 G 段冒充 D 出行）
    assert plan_transfers(
        direct_found=_found(), get_routes=_routes(trains=trains), types=["D"],
        max_minutes=300, origin_city_norm="深圳",
    ) == []


def test_new_high_speed_types_can_transfer():
    """2026 版 T/K（300/250 km/h）属于高速，选中时必须能作为中转两段。"""
    trains = [
        _tr("T1", "IZQ", "GLZ", "08:55", "11:10", 135),
        _tr("K1", "IZQ", "GLZ", "08:50", "12:00", 190),
        _tr("V1", "IZQ", "GLZ", "08:50", "12:00", 190),
    ]
    plans = plan_transfers(
        direct_found=_found(), get_routes=_routes(trains=trains), types=["G", "T"],
        max_minutes=300, origin_city_norm="深圳",
    )
    assert len(plans) == 1 and plans[0]["legs"][1]["code"] == "T1"
    # 只选 K 时第一段 G1 不合法
    assert plan_transfers(
        direct_found=_found(), get_routes=_routes(trains=_routes_trains()), types=["K"],
        max_minutes=300, origin_city_norm="深圳",
    ) == []


def _routes_trains():
    return [_tr("G2", "IZQ", "GLZ", "09:10", "11:10", 120, 150.0)]


def test_excludes_same_city_and_origin():
    hub_city_dest = _st("GZQ", "广州站", "广州市", "广州", "越秀区")
    same = _routes(dest=hub_city_dest, trains=[_tr("G2", "IZQ", "GZQ", "09:10", "09:30", 20)])
    assert plan_transfers(
        direct_found=_found(), get_routes=same, types=["G"], max_minutes=300,
        origin_city_norm="深圳",
    ) == []
    origin_dest = _st("SZQ", "深圳北", "深圳市", "深圳", "龙华区")
    back = _routes(dest=origin_dest, trains=[_tr("G2", "IZQ", "SZQ", "09:10", "09:40", 30)])
    assert plan_transfers(
        direct_found=_found(), get_routes=back, types=["G"], max_minutes=300,
        origin_city_norm="深圳",
    ) == []


def test_hub_too_late_is_skipped():
    near_max = {
        GZ.code: {
            "station": GZ,
            "distance": 100.0,
            "trains": [_tr("G1", "SZQ", "IZQ", "08:00", "12:50", 290)],
        }
    }
    assert plan_transfers(
        direct_found=near_max, get_routes=_routes(), types=["G"], max_minutes=300,
        origin_city_norm="深圳",
    ) == [], "枢纽到达太晚没有第二段的时间，不应进入估算"


def test_missing_price_leaves_total_empty():
    trains = [_tr("G2", "IZQ", "GLZ", "09:10", "11:10", 120, price=None)]
    plans = plan_transfers(
        direct_found=_found(), get_routes=_routes(trains=trains), types=["G"],
        max_minutes=300, origin_city_norm="深圳",
    )
    assert len(plans) == 1 and plans[0]["price"] is None


def test_transfer_for_tier_filters_direct_and_budget():
    plans = [
        {
            "station": "桂林北", "city": "桂林", "city_norm": "桂林", "minutes": 190,
            "county": "叠彩区", "province": "自治区", "lng": 1.0, "lat": 2.0, "wait": 40,
            "hub": "广州市", "hub_station": "广州南", "price": 225.0, "estimated": True, "legs": [],
        }
    ]
    assert transfer_for_tier(plans, 180, set()) == [], "超过档位上限"
    assert [p["city"] for p in transfer_for_tier(plans, 240, set())] == ["桂林"]
    assert transfer_for_tier(plans, 240, {"桂林"}) == [], "该档有直达就不推中转"
    out = transfer_for_tier(plans, 240, set())
    assert "city_norm" not in out[0], "内部字段不进入响应"
