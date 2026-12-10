"""OD 缓存的读取语义（跨日复用）。

`od_cache` 是整个产品最贵的数据，所有"能不能到"都由它回答。读取规则错一条，
结果就会静默偏差 —— 不报错、只是少了车站。这组测试守五条：

  1. 精确日期优先；
  2. 复用窗口内取**最近**的一天；
  3. 窗口内只要有一天真查到过车次，就不能被另一天的空响应遮住；
  4. 窗口为 0 表示不复用（严格按当天）；
  5. 坏数据（非 JSON）当作没有，不能让整个查询崩掉。
"""

from __future__ import annotations

from pathlib import Path

from app.repos.cache_repo import CacheRepo

DATE = "2026-12-10"


def test_exact_date_wins(tmp_path: Path):
    cache = CacheRepo(tmp_path / "od.db")
    cache.put_od("IOQ", "IZQ", DATE, ["today"])
    cache.put_od("IOQ", "IZQ", "2026-12-09", ["yesterday"])

    hit = cache.get_od_nearby("IOQ", "IZQ", DATE, 10)

    assert hit is not None
    payload, source = hit
    assert payload == ["today"] and source == DATE
    cache.close()


def test_nearest_date_within_window(tmp_path: Path):
    cache = CacheRepo(tmp_path / "od.db")
    cache.put_od("IOQ", "IZQ", "2026-12-01", ["old"])
    cache.put_od("IOQ", "IZQ", "2026-12-08", ["close"])

    payload, source = cache.get_od_nearby("IOQ", "IZQ", DATE, 30)

    assert payload == ["close"] and source == "2026-12-08"
    cache.close()


def test_empty_payload_does_not_shadow_real_data(tmp_path: Path):
    """空响应（`[]`）遮住三天前的非空结果，就会把一座可达城市判成不可达。

    这与 12-09 的事故同型：空响应被当成结论。窗口内只要查到过车次，
    就要用那份数据，宁可时刻表旧几天。
    """
    cache = CacheRepo(tmp_path / "od.db")
    cache.put_od("IOQ", "IZQ", DATE, [])  # 今天的空响应
    cache.put_od("IOQ", "IZQ", "2026-12-07", ["has-trains"])  # 三天前有车

    hit = cache.get_od_nearby("IOQ", "IZQ", DATE, 30)

    assert hit is not None
    payload, source = hit
    assert payload == ["has-trains"], "非空结果不能被空响应遮住"
    assert source == "2026-12-07"
    cache.close()


def test_all_empty_returns_newest_empty(tmp_path: Path):
    """全是空响应时，如实返回最近的那条空 —— 不要假装有数据。"""
    cache = CacheRepo(tmp_path / "od.db")
    cache.put_od("IOQ", "IZQ", "2026-12-05", [])
    cache.put_od("IOQ", "IZQ", DATE, [])

    payload, source = cache.get_od_nearby("IOQ", "IZQ", DATE, 30)

    assert payload == [] and source == DATE
    cache.close()


def test_zero_window_disables_reuse(tmp_path: Path):
    cache = CacheRepo(tmp_path / "od.db")
    cache.put_od("IOQ", "IZQ", "2026-12-09", ["yesterday"])

    assert cache.get_od_nearby("IOQ", "IZQ", DATE, 0) is None
    cache.close()


def test_window_boundary(tmp_path: Path):
    cache = CacheRepo(tmp_path / "od.db")
    cache.put_od("IOQ", "IZQ", "2026-11-10", ["too-old"])  # 30 天前，刚好边界外

    assert cache.get_od_nearby("IOQ", "IZQ", DATE, 29) is None, "超出窗口不能复用"
    assert cache.get_od_nearby("IOQ", "IZQ", DATE, 30) is not None, "刚好 30 天应可复用"
    cache.close()


def test_nearby_is_scoped_to_the_same_pair(tmp_path: Path):
    """跨日复用不能跨线路：A→B 的数据绝不能回答 A→C。"""
    cache = CacheRepo(tmp_path / "od.db")
    cache.put_od("IOQ", "IZQ", "2026-12-09", ["wrong-pair"])

    assert cache.get_od_nearby("IOQ", "TLU", DATE, 30) is None
    cache.close()


def test_corrupt_payload_is_treated_as_missing(tmp_path: Path):
    cache = CacheRepo(tmp_path / "od.db")
    with cache._lock, cache._conn:
        cache._conn.execute(
            "INSERT INTO od_cache(from_code,to_code,travel_date,payload,fetched_at) VALUES(?,?,?,?,?)",
            ("IOQ", "IZQ", DATE, "{not json", 0),
        )

    assert cache.get_od("IOQ", "IZQ", DATE) is None, "坏数据应当作没有，而不是抛异常"
    assert cache.get_od_nearby("IOQ", "IZQ", DATE, 30) is None
    cache.close()


def test_put_od_is_idempotent_per_date(tmp_path: Path):
    """同一 (出发, 到达, 日期) 只应有一行，重复抓取覆盖旧值。"""
    cache = CacheRepo(tmp_path / "od.db")
    cache.put_od("IOQ", "IZQ", DATE, ["v1"])
    cache.put_od("IOQ", "IZQ", DATE, ["v2"])

    assert cache.od_count() == 1
    payload, _ = cache.get_od("IOQ", "IZQ", DATE)
    assert payload == ["v2"]
    cache.close()
