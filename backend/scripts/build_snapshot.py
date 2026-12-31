"""冷启动快照构建：慢速、可续、可中断、按城市逐个交付。

为什么单独一个脚本：12306 的拦截是 IP 级的，一次几百个请求必然踩线。
所以"全量数据"不能靠用户点一次搜索来跑，而要在后台按很低的速度慢慢攒，
攒完导出 snapshot.db；发布版不再随安装包分发，而是压成 snapshot.db.gz 放到 Release，
桌面端首次启动时后台下载并导入（tools/publish_desktop_snapshot.py 发布），打开即可快速出结果。

核心节拍是"跑一轮、歇一会儿、再跑一轮"：
  --budget 130  表示这一轮最多发 130 个请求，到点主动收工，绝不硬撞风控

用法：
  # 一轮跑一个城市（推荐）。v16 起抓取固定扫 5 小时档，1–4 小时档由同一批车次派生
  python backend/scripts/build_snapshot.py --cities 深圳 --budget 130

  # 一轮跑多个城市，跑完自动导出快照
  python backend/scripts/build_snapshot.py --cities 深圳,广州,北京 --budget 130

重复执行会自动跳过已缓存的线路（断点续传）。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.script_settings import script_settings  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402
from app.crawler.client import TwelveClient  # noqa: E402
from app.crawler.parser import DEFAULT_TRAIN_TYPES  # noqa: E402
from app.repos.cache_repo import CacheRepo  # noqa: E402
from app.repos.station_repo import get_station_repo  # noqa: E402
from app.services.reach_service import ReachService  # noqa: E402


async def build_one(service: ReachService, client: TwelveClient, city: str, minutes: int) -> dict:
    async def emit(evt: dict) -> None:
        phase = evt.get("phase")
        if phase == "querying" and evt.get("done", 0) % 25 == 0:
            print(f"    {evt.get('message')}", flush=True)
        elif phase in ("origin", "blocked", "budget", "done"):
            print(f"    [{phase}] {evt.get('message', '')}", flush=True)

    t0 = time.time()
    result = await service.search(city, minutes, None, list(DEFAULT_TRAIN_TYPES), True, emit)
    result["_elapsed"] = round(time.time() - t0, 1)
    return result


async def run(args) -> int:
    settings = script_settings(
        rate_per_sec=args.rate,
        burst_size=20,
        pause_seconds=45,
        max_concurrency=1,
        max_requests_per_run=args.budget,
        # 构建离线快照时比桌面端更严格：快照一旦打进包里就要用好几周，
        # 用 3 天内的车次才算「新鲜」。桌面端是实时查询，用户自己会点刷新，
        # 所以那边沿用 config 的 7 天，不必跟着收紧。
        cache_reuse_days=args.reuse_days,
        # 构建必须靠「旧缓存算未命中」把线路刷新到新日期，不能被交互查询的
        # stale_fallback 兜底（默认 45 天）挡住，否则永远抓不到新数据
        stale_fallback_days=0,
        # 抓取脚本必须联网：config.json 的「离线模式」只约束桌面查询，不能把构建卡死
        offline=False,
    )

    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(settings.db_path)
    client = TwelveClient(settings)
    service = ReachService(settings, repo, cache, client)

    cities = [c.strip() for c in args.cities.replace("，", ",").split(",") if c.strip()]
    minutes = round(args.hours * 60)
    budget_text = args.budget if args.budget else "不限"

    # 并发闸：定时任务和手动跑撞在一起，两条爬虫同时发请求 = 速率翻倍，
    # 必被 302 拦一次（代价是再等半小时）。冷却闸只看「上一轮结束时间」，
    # 挡不住「另一轮正在跑」，所以另记一个开始时间。
    started_raw = cache.get_meta("build_started_at")
    finished_raw = cache.get_meta("last_build_finished_at")
    if started_raw and not args.force:
        age_min = (time.time() - float(started_raw)) / 60
        already_finished = finished_raw and float(finished_raw) >= float(started_raw)
        if not already_finished and age_min < 45:
            print(
                f"另一轮 {age_min:.0f} 分钟前已经开始，还在跑（45 分钟内的开始时间视为未结束）。"
                "同时跑两条会双倍速率，直接退让。",
                flush=True,
            )
            cache.close()
            return 4
    # 冷却闸：上一轮刚跑完就接着跑，几乎是必被拦的（实测隔 6 分钟就 302 了）
    last = cache.get_meta("last_build_finished_at")
    if last and not args.force:
        idle = time.time() - float(last)
        if idle < args.min_interval * 60:
            remain = args.min_interval * 60 - idle
            remain_text = f"{remain / 60:.0f} 分钟" if remain >= 60 else f"{remain:.0f} 秒"
            print(
                f"上一轮结束才 {idle / 60:.0f} 分钟，建议再等约 {remain_text}。"
                f"确实要现在跑请加 --force",
                flush=True,
            )
            cache.close()
            return 3

    # 两道闸都过了才记「开始」：冷却被拒的那次不能留下假的进行中标记，
    # 否则下一次（哪怕是 30 分钟后）会被自己的并发闸挡住
    cache.set_meta("build_started_at", str(time.time()))

    print(f"开始：{len(cities)} 个城市 × {minutes} 分钟，速率 {args.rate}/s，本轮预算 {budget_text}", flush=True)

    # 运行时长上限：速率为 0.33/s 时连续跑一小时会撞风控（实测 16:13 被重定向到
    # error.html）。限时比降速更有效 —— 风控看的是时间窗口内的累计请求量。
    deadline = time.time() + args.run_minutes * 60 if args.run_minutes > 0 else None
    if deadline:
        print(f"本轮最多跑 {args.run_minutes} 分钟，到点主动收工", flush=True)

    stopped = False
    try:
        for city in cities:
            if deadline is not None and time.time() >= deadline:
                print("  ⏸ 已跑满规定时长，主动收工（剩余城市留给下一轮）", flush=True)
                break
            if stopped or client.blocked:
                print(f"  跳过 {city}（本轮已收工）", flush=True)
                continue
            before = client.sent
            print(f"\n▶ {city}", flush=True)
            result = await build_one(service, client, city, minutes)
            stats = result.get("stats", {})
            print(
                f"  ✔ {stats.get('station_count')} 站 / {stats.get('county_count')} 县区，"
                f"查询 {stats.get('queried')} 条（缓存 {stats.get('cache_hits')}），"
                f"本轮耗费 {client.sent - before} 次请求，用时 {result['_elapsed']}s"
            )
            if stats.get("blocked"):
                print("  ⚠ 被限流中断，已获取的部分仍有效，请过 25 分钟再续")
                break
            if stats.get("budget_exhausted"):
                print("  ⏸ 本轮预算用尽，先收工")
                stopped = True
            else:
                # 这一城的可达线路已经全部查完（不是被预算截断）。
                # 记下来，否则队列下次还会挑它：低覆盖城市（哈尔滨 70 组、长春 98 组）
                # 受地理半径限制永远够不到队列阈值，反复选中只会 100% 命中缓存、白耗一轮。
                cache.mark_city_done(city)
    finally:
        sent_total = client.sent
        target = settings.data_dir / "snapshot.db"
        if sent_total:
            # 定期体检：有缓存证据却被标成「无高铁」的站自动翻正，无证据负标记删除
            health = cache.audit_station_hsr()
            if health["flipped"] or health["removed"]:
                print(
                    f"\n站标体检：翻正 {health['flipped']} 条 / 清理无证据负标记 "
                    f"{health['removed']} 条（保留 {health['kept']} 条）"
                )
            cache.export_snapshot(target)
            print(f"\n快照已导出：{target}（{target.stat().st_size / 1024 / 1024:.1f} MB）")
            if getattr(settings, "cache_gc_enabled", True):
                try:
                    gc = cache.gc_old_generations(
                        od_keep=settings.od_keep_generations,
                        reach_keep=settings.reach_keep_generations,
                        batch=settings.gc_batch_size,
                    )
                    if gc["od_deleted"] or gc["reach_deleted"]:
                        print(
                            f"按代清理旧缓存：OD {gc['od_deleted']} 条 / "
                            f"结果 {gc['reach_deleted']} 条（剩余 {gc['od_remaining']} / {gc['reach_remaining']}）"
                        )
                except Exception as exc:  # noqa: BLE001
                    print(f"按代清理失败（不影响本轮，继续）：{exc}")
            print(f"本次共发出 {sent_total} 次请求；库里累计 {cache.od_count()} 条 OD 记录")
            # 冷却闸按「实际发出的 HTTP 请求量」算，不按「这一轮跑过」算：
            # 大量命中缓存、只漏了几条线路的微刷新（例如 188 组候选缓存 186、实发 2 次）
            # 对风控几乎无感，不该白占 25 分钟窗口；真正扫了一整批（≥ 阈值）才冷却。
            # 阈值 20 对齐客户端的停顿批次（每 20 次停 45 秒）；--cooldown-min-requests 0 可恢复旧行为。
            if sent_total >= args.cooldown_min_requests:
                cache.set_meta("last_build_finished_at", str(time.time()))
                print(f"建议 {args.min_interval} 分钟后再跑下一轮，否则很容易触发拦截")
            else:
                # 不记冷却，但要把「进行中」标记收尾，否则 45 分钟并发闸会挡住紧接着的下一轮
                cache.set_meta("build_started_at", cache.get_meta("last_build_finished_at") or "0")
                print(
                    f"本轮仅 {sent_total} 次请求（< {args.cooldown_min_requests}），"
                    "量级可忽略，不占冷却窗口"
                )
        else:
            # 0 请求 = 候选线路全是缓存命中，一个字节都没变。两个后果要一起处理：
            #   1. 不能记冷却 —— 没发请求就没有被限流的风险，白占 25 分钟窗口。
            #      实测昆明这轮（57 组候选全查过、3 小时只到 14 站）就是这么空转的，
            #      而剩下还没跑的城市里还有一批同类型（地理天花板）。
            #   2. 不能留下「进行中」标记 —— 否则 45 分钟并发闸会挡住紧接着试下一座。
            #      把开始时间拉回上一次结束时间，等于「这条记录已经收尾」。
            cache.set_meta("build_started_at", cache.get_meta("last_build_finished_at") or "0")
            print(f"\n本轮 0 请求（{cache.od_count()} 条 OD 不变），不导出快照、不占冷却")
        await client.close()
        cache.close()

    # 7 = 这一城没有任何待查线路，调用方（build_queue）可以直接换下一座
    return 0 if sent_total else 7


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cities", default="深圳", help="逗号分隔，如 深圳,广州")
    ap.add_argument("--hours", type=float, default=5.0,
                    help="返回/展示的档位（默认 5 小时）。抓取始终只扫 5 小时档，"
                         "1–4 小时档由同一批原始车次派生并一并落缓存")
    ap.add_argument("--rate", type=float, default=0.33, help="每秒请求数，宁小勿大")
    ap.add_argument("--limit", type=int, default=0,
                    help="已废弃：候选站不再按数量截断，请用 --budget 控制单轮请求量（保留仅为兼容旧脚本）")
    ap.add_argument("--budget", type=int, default=280, help="本轮最多请求数，0 为不限（默认 280：覆盖最大城 267 组，一轮刷完一城）")
    ap.add_argument("--min-interval", type=int, default=25, help="两轮之间至少间隔多少分钟")
    ap.add_argument(
        "--cooldown-min-requests",
        type=int,
        default=20,
        help="本轮实际发出的 HTTP 请求达到多少次才占 --min-interval 冷却（默认 20）。"
             "大量命中缓存、只漏几条线路的微刷新（如实发 2 次）不到阈值就不占冷却，可立刻再跑；"
             "传 0 恢复「只要有请求就冷却」的旧行为",
    )
    ap.add_argument(
        "--reuse-days",
        type=int,
        default=3,
        help="时刻表跨日复用窗口（天）。快照要打进包里用好几周，所以比桌面端"
        "（config 的 7 天）更严格；传 0 表示只认同一天的缓存，用于强制刷新车次",
    )
    ap.add_argument("--run-minutes", type=int, default=0,
                    help="本轮最多运行多少分钟，到点主动收工（0 为不限）。风控看时间窗口内的累计请求量，"
                         "限时比降速更有效")
    ap.add_argument("--force", action="store_true", help="忽略冷却闸，立刻开跑（不推荐）")
    args = ap.parse_args()

    setup_logging("WARNING")
    sys.exit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
