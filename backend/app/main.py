"""FastAPI 入口：生命周期、中间件、错误处理、静态资源。"""

from __future__ import annotations

import logging
import socket
import sys
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import reach, runtime, settings, share, snapshot, stations, update, weather
from app.core import appconfig
from app.core.config import get_settings, app_root, user_data_dir
from app.core.errors import AppError
from app.core.logging import request_id_ctx, setup_logging
from app.crawler.client import TwelveClient
from app.repos.cache_repo import CacheRepo
from app.repos.station_repo import get_station_repo
from app.services.reach_service import ReachService
from app.services.settings_service import SettingsService
from app.services.snapshot_service import SnapshotService
from app.services.update_service import UpdateService
from app.services.weather_service import WeatherService
from app import __version__ as APP_VERSION
from app.services.task_hub import TaskHub

log = logging.getLogger(__name__)


def web_dir() -> Path | None:
    """前端构建产物目录（开发态在 frontend/dist，打包后在 _MEIPASS/web）。"""
    candidates = [app_root() / "web", app_root().parent / "frontend" / "dist"]
    for c in candidates:
        if (c / "index.html").exists():
            return c
    return None


def start_cache_maintenance(
    cache: CacheRepo,
    settings,
    *,
    startup_delay: float = 60.0,
    debounce: float = 30.0,
    stop_event: threading.Event | None = None,
) -> threading.Thread:
    """后台按代清理旧缓存：不阻塞桌面端服务就绪，失败只告警。

    不按日期删：只看同一线路/维度是否已有更新数据（见 docs/本地缓存清理-详细设计.md）。
    启动后延迟执行一次；之后每当 put_od/put_reach 写库（cache.gc_event）就防抖再跑。
    """

    def _run_gc() -> None:
        if not getattr(settings, "cache_gc_enabled", True):
            return
        try:
            res = cache.gc_old_generations(
                od_keep=settings.od_keep_generations,
                reach_keep=settings.reach_keep_generations,
                batch=settings.gc_batch_size,
            )
            if res.get("od_deleted") or res.get("reach_deleted"):
                log.info(
                    "按代清理旧缓存：OD %d 条 / 结果 %d 条（剩余 %d / %d）",
                    res["od_deleted"],
                    res["reach_deleted"],
                    res.get("od_remaining", -1),
                    res.get("reach_remaining", -1),
                )
        except Exception as exc:  # noqa: BLE001
            log.warning("缓存清理失败（不影响使用）：%s", exc)

    stop = stop_event or threading.Event()

    def _loop() -> None:
        if stop.wait(startup_delay):
            return
        _run_gc()
        event = getattr(cache, "gc_event", None)
        if event is None:
            return
        while not stop.is_set():
            if not event.wait(timeout=0.25):
                continue
            event.clear()
            if stop.wait(debounce):
                return
            _run_gc()

    thread = threading.Thread(target=_loop, name="cache-maintenance", daemon=True)
    thread.start()
    return thread


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    appconfig.apply_to_settings(settings)
    setup_logging(settings.log_level)
    log.info("启动 The Passenger, 数据目录=%s", settings.user_data_dir)

    repo = get_station_repo(settings.data_dir)
    cache = CacheRepo(settings.db_path)
    client = TwelveClient(settings)

    # 开发态/旧包兼容：如果 data 目录里还带着 snapshot.db 就直接并入本地缓存。
    # 发布版安装包已不再内置它 —— 首次运行由 SnapshotService 联网下载（见下方 start）。
    bundled_snapshot = settings.data_dir / "snapshot.db"
    if bundled_snapshot.exists():
        try:
            moved = cache.import_snapshot(bundled_snapshot)
            if moved:
                log.info("已导入本地快照 %d 条 OD 记录", moved)
        except Exception as exc:  # noqa: BLE001
            log.warning("快照导入失败：%s", exc)

    # 按代清理放后台线程（不按日期、不 VACUUM）：服务先就绪，抢不到锁就跳过本轮，
    # 绝不阻塞启动或吞掉异常（v0.6.3 启动 VACUUM 卡 40 秒事故的教训）。
    start_cache_maintenance(cache, settings)

    app.state.settings = settings
    app.state.station_repo = repo
    app.state.cache = cache
    app.state.client = client
    app.state.reach_service = ReachService(settings, repo, cache, client)
    app.state.hub = TaskHub()
    app.state.update_service = UpdateService(settings, APP_VERSION)
    app.state.settings_service = SettingsService(settings, cache, APP_VERSION)
    app.state.weather_service = WeatherService(settings)
    snapshot_service = SnapshotService(settings, cache)
    app.state.snapshot_service = snapshot_service
    # 首次启动（本地还没有导入过快照标记）后台下载，不阻塞服务启动与在线查询
    if settings.snapshot_auto_download and not settings.offline:
        try:
            snapshot_service.start()
        except Exception as exc:  # noqa: BLE001
            log.warning("启动离线快照下载失败（不影响使用）：%s", exc)

    yield

    await app.state.hub.shutdown()
    snapshot_service.close()
    await client.close()
    cache.close()


def create_app() -> FastAPI:
    app = FastAPI(title="The Passenger API", version="0.1.0", lifespan=lifespan, docs_url="/api/docs")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def attach_request_id(request: Request, call_next):
        rid = uuid.uuid4().hex[:8]
        request_id_ctx.set(rid)
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        return response

    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        from app.core.logging import request_id_ctx as ctx

        return JSONResponse(status_code=exc.http_status, content=exc.to_payload(ctx.get()))

    @app.exception_handler(Exception)
    async def handle_unexpected(_: Request, exc: Exception) -> JSONResponse:
        log.exception("未捕获异常: %s", exc)
        from app.core.logging import request_id_ctx as ctx

        return JSONResponse(
            status_code=500,
            content={"error": {"code": "internal_error", "message": "服务内部错误", "request_id": ctx.get()}},
        )

    @app.get("/api/health")
    async def health() -> dict:
        return {"status": "ok"}

    @app.get("/api/ready")
    async def ready(request: Request) -> dict:
        repo = request.app.state.station_repo
        return {"status": "ready", "stations": repo.size}

    app.include_router(reach.router)
    app.include_router(stations.router)
    app.include_router(update.router)
    app.include_router(settings.router)
    app.include_router(share.router)
    app.include_router(weather.router)
    app.include_router(runtime.router)
    app.include_router(snapshot.router)

    dist = web_dir()
    if dist:
        app.mount("/", StaticFiles(directory=str(dist), html=True), name="web")
        log.info("已挂载前端静态资源：%s", dist)

    return app


app = create_app()


def pick_port(preferred: int = 0) -> int:
    if preferred:
        return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> None:
    """桌面端入口：以 127.0.0.1 随机端口启动，仅监听回环地址。"""
    import uvicorn

    settings = get_settings()
    setup_logging(settings.log_level)
    port = pick_port(settings.port)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)


if __name__ == "__main__":
    if "--serve" in sys.argv:
        main()
    else:
        print("用法: python -m app.main --serve")
