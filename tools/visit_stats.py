"""看访问统计：读 Abacus 上的计数器，打印成一张表。

计数器由前端 `src/analytics.ts` 写入（`GET /hit/命名空间/键` 加一），
这里只读（`GET /get/...`），不会让数字变大。

用法：
  python tools/visit_stats.py                # 最近 14 天
  python tools/visit_stats.py --days 30
  python tools/visit_stats.py --ns tp-test   # 看验证用的临时命名空间

为什么不用后端：这个产品没有服务端，移动端是纯静态包。计数器服务一个 URL
就是一个计数器，代价是只能在别人的域名上放几个数字 —— 没有任何设备标识，
也读不到访问者信息，只数"发生了几次"。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import time
import urllib.parse
import urllib.request
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

BASE = "https://abacus.jasoncameron.dev"
DEFAULT_NS = "the-passenger"
# Abacus 的键只接受这组字符，中文必须转成 ASCII（与前端 analytics.ts::cityKey 一致）
KEY_RE = re.compile(r"^[A-Za-z0-9_\-.]{3,64}$")


def _city_key(city: str) -> str:
    """城市简称 → Abacus 键：city-<UTF-8 十六进制>（深圳 → city-e6b7b1e59cb3）。"""
    name = (city or "").strip()
    if name.endswith("市"):
        name = name[:-1]
    if not name:
        return ""
    return "city-" + name.encode("utf-8").hex()


def read(ns: str, key: str, tries: int = 3) -> int:
    """读一个计数器。还没人碰过的键是 404，按 0 算。

    并发多了这个服务会掐连接（URLError），所以带两次重试、并发也压在 4 —— 键一共
    十来个，顺序读也就两秒，没必要为快一倍把准确性搭进去。
    """
    if not KEY_RE.fullmatch(key or ""):
        return -1  # 键不合 Abacus 规则（如未转 ASCII 的中文）会被 400
    url = f"{BASE}/get/{ns}/{urllib.parse.quote(key)}"
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=12) as r:
                return int(json.loads(r.read().decode("utf-8")).get("value") or 0)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return 0
            if e.code in (429, 500, 502, 503) and attempt < tries - 1:
                time.sleep(0.4 * (attempt + 1))
                continue
            return -1  # 非重试类 HTTP 错误也不能让整张表崩掉
        except (urllib.error.URLError, TimeoutError):
            if attempt < tries - 1:
                time.sleep(0.4 * (attempt + 1))
                continue
            return -1  # 网络不通：和"真的是 0"分开，否则会误判成没人用
    return -1


def bar(n: int, width: int = 24) -> str:
    if n <= 0:
        return ""
    return "█" * max(1, round(width * n / peak_ref[0])) if peak_ref[0] else ""


peak_ref = [1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ns", default=DEFAULT_NS, help="计数器命名空间")
    ap.add_argument("--days", type=int, default=14, help="看最近多少天（默认 14）")
    args = ap.parse_args()

    today = date.today()
    days = [today - timedelta(days=i) for i in range(args.days - 1, -1, -1)]
    day_keys = [f"d-{d:%Y%m%d}" for d in days]
    fixed = ["launch", "launch-app", "launch-desktop", "newdevice", "standalone", "search",
             "theme-light", "theme-dark", "theme-auto"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        day_vals = list(pool.map(lambda k: read(args.ns, k), day_keys))
        vals = dict(zip(fixed, pool.map(lambda k: read(args.ns, k), fixed)))

    if any(v < 0 for v in day_vals + list(vals.values())):
        print("连不上计数器服务（abacus.jasoncameron.dev），检查网络或稍后再试")
        return 2

    peak_ref[0] = max(day_vals + [1])

    print(f"高铁旅人 · 访问统计   命名空间 {args.ns}   本地时区 {today}")
    print()
    print("最近 {} 天".format(args.days))
    for d, v in zip(days, day_vals):
        mark = " ← 今天" if d == today else ""
        print(f"  {d:%m-%d}  {v:>4}  {bar(v)}{mark}")

    total_days = sum(1 for v in day_vals if v)
    active = sum(day_vals)
    print()
    print(f"  有记录的天数  {total_days} / {args.days}")
    print(f"  这些天合计    {active}")
    if total_days:
        print(f"  日均（有记录） {active / total_days:.1f}")
    print()
    print("累计")
    rows = [
        ("网页 / PWA 启动", vals["launch"]),
        ("APK 启动", vals["launch-app"]),
        ("桌面端启动", vals["launch-desktop"]),
        ("首装设备", vals["newdevice"]),
        ("从主屏幕图标启动", vals["standalone"]),
        ("查询次数", vals["search"]),
        ("外观切到 日常", vals["theme-light"]),
        ("外观切到 深色", vals["theme-dark"]),
        ("外观切到 跟随系统", vals["theme-auto"]),
    ]
    for label, n in rows:
        print(f"  {label:<16}{n:>6}")

    # 城市维度计数：前端查询成功时打点，build_queue --by sla 用它按真实热度调 SLA
    cities = _city_list()
    with ThreadPoolExecutor(max_workers=4) as pool:
        city_vals = dict(zip(cities, pool.map(lambda c: read(args.ns, _city_key(c)), cities)))
    ranked = sorted(
        ((c, v) for c, v in city_vals.items() if v > 0), key=lambda kv: (-kv[1], kv[0])
    )
    print()
    print("  城市查询热度（匿名计数，用于 SLA）")
    if not ranked:
        print("    暂无城市维度计数（新版本前端查询成功后才会写入）")
    else:
        top = ranked[:15]
        peak = top[0][1]
        for c, v in top:
            filled = "█" * max(1, round(24 * v / peak))
            print(f"    {c:<10}{v:>6}  {filled}")
        if len(ranked) > len(top):
            print(f"    其余 {len(ranked) - len(top)} 座城市略")
    return 0


def _city_list() -> list[str]:
    root = Path(__file__).resolve().parents[1]
    index = root / "frontend" / "public" / "static-data" / "index.json"
    if index.exists():
        try:
            cities = [
                str(c.get("city"))
                for c in json.loads(index.read_text(encoding="utf-8")).get("cities", [])
                if c.get("city")
            ]
            if cities:
                return cities
        except (ValueError, OSError):
            pass
    sys.path.insert(0, str(root / "backend"))
    sys.path.insert(0, str(root / "backend" / "scripts"))
    from build_queue import QUEUE

    return list(QUEUE)


if __name__ == "__main__":
    raise SystemExit(main())
