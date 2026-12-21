"""station_hsr 体检：按 od_cache 反查并自动翻正/清理误标。

两类误标：
  1. 被标成「无高铁」（has_hsr=0），但 od_cache 里该站自身（from_code 或 to_code）
     确实出现过 X/G/T/K/D/C 车次 —— 翻成 1；
  2. 负标记没有任何非空响应作依据（只由空响应/失败推断）—— 直接删掉，回到未知。

构建快照 / 导出静态包时自动调用（CacheRepo.audit_station_hsr），
tools/fix_station_hsr.py 也可单独跑。
"""

from __future__ import annotations

import json
import sqlite3

from app.crawler.parser import parse_result


def classify_station(con: sqlite3.Connection, code: str) -> tuple[str, bool]:
    """返回 (结论, 是否见过非空响应)；结论：hsr / negative / unproven。"""
    rows = con.execute(
        "SELECT payload FROM od_cache WHERE to_code=? OR from_code=? LIMIT 8", (code, code)
    ).fetchall()
    if not rows:
        return "unproven", False
    nonempty = False
    for r in rows:
        try:
            trains = parse_result(json.loads(r["payload"]))
        except Exception:  # noqa: BLE001 坏数据跳过
            continue
        if trains:
            nonempty = True
        if any(t.is_hsr and (t.to_code == code or t.from_code == code) for t in trains):
            return "hsr", True
    return ("negative" if nonempty else "unproven"), nonempty


def fix_station_hsr(con: sqlite3.Connection, apply: bool = True) -> dict:
    """体检并（apply=True 时）写库；返回计数，供日志与测试断言。"""
    if con.row_factory is None:
        con.row_factory = sqlite3.Row
    zeros = [r["code"] for r in con.execute("SELECT code FROM station_hsr WHERE has_hsr=0")]
    flip: list[str] = []
    unproven: list[str] = []
    kept = 0
    for code in zeros:
        verdict, _ = classify_station(con, code)
        if verdict == "hsr":
            flip.append(code)
        elif verdict == "unproven":
            unproven.append(code)
        else:
            kept += 1

    if apply:
        if flip:
            con.executemany(
                "UPDATE station_hsr SET has_hsr=1 WHERE code=?", [(c,) for c in flip]
            )
        if unproven:
            con.executemany("DELETE FROM station_hsr WHERE code=?", [(c,) for c in unproven])
        con.commit()
    return {
        "checked": len(zeros),
        "flipped": len(flip),
        "removed": len(unproven),
        "kept": kept,
    }
