"""用户设置：数据目录迁移、更新开关、离线模式。"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from app.core import appconfig
from app.core.errors import BadRequest
from app.repos.cache_repo import CacheRepo

log = logging.getLogger(__name__)

# 我们会在数据目录里创建的文件（迁移时只动这些，绝不碰用户的其它东西）
OWNED = ("passenger.db", "passenger.db-wal", "passenger.db-shm")
OWNED_DIRS = ("updates",)


class SettingsService:
    def __init__(self, settings, cache, app_version: str = "unknown"):
        self.settings = settings
        self.cache = cache
        self.app_version = app_version

    # ---------------------------------------------------------------- #
    def current(self) -> dict:
        return {
            "data_dir": str(self.settings.user_data_dir),
            "default_data_dir": str(appconfig.default_data_dir()),
            "auto_update": bool(self.settings.auto_update),
            "offline": bool(self.settings.offline),
            "db_size_mb": round(_db_size(self.settings.db_path) / 1024 / 1024, 1),
            "cache": self.cache.stats(),
        }

    # ---------------------------------------------------------------- #
    def clear_cache(self, scope: str) -> dict:
        """清缓存自救：results 只清派生结果，all 连原始数据一起清。"""
        if scope == "results":
            n = self.cache.clear_results()
        elif scope == "all":
            n = self.cache.clear_all()
        else:
            raise BadRequest("scope 只能是 results 或 all")
        log.info("用户清空缓存 scope=%s，删除 %d 条", scope, n)
        return {"ok": True, "deleted": n, "db_size_mb": round(_db_size(self.settings.db_path) / 1024 / 1024, 1)}

    # ---------------------------------------------------------------- #
    def export_diagnostics(self) -> dict:
        """把版本、环境、库统计、配置和日志尾部打包成一个 txt 交给用户反馈问题。

        绝不包含任何用户隐私内容（本项目本来就不采集），只有运行状态。
        """
        import platform

        data_dir = Path(self.settings.user_data_dir)
        lines: list[str] = []
        add = lines.append

        add("高铁旅人 · 诊断信息")
        add("=" * 40)
        add(f"生成时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")
        add(f"应用版本: {self.app_version}")
        add(f"平台: {platform.platform()}")
        add(f"Python: {platform.python_version()}")
        add(f"打包运行: {bool(getattr(sys, 'frozen', False))}")
        add("")
        add("-- 数据位置 --")
        add(f"数据目录: {data_dir}")
        add(f"数据库: {self.settings.db_path}")
        add(f"库体积: {round(_db_size(self.settings.db_path) / 1024 / 1024, 1)} MB")
        add("")
        add("-- 缓存统计 --")
        for k, v in self.cache.stats().items():
            add(f"{k}: {v}")
        add(f"上次按代清理: {self.cache.get_meta('gc_last_at', '-')}")
        add(f"上次清理结果: {self.cache.get_meta('gc_last_result', '-')}")
        add("")
        add("-- 运行参数 --")
        for key in (
            "rate_per_sec",
            "max_concurrency",
            "burst_size",
            "pause_seconds",
            "cache_reuse_days",
            "empty_reuse_days",
            "empty_reuse_first_days",
            "empty_reuse_second_days",
            "empty_probe_days",
            "empty_probe_budget",
            "stale_fallback_days",
            "cache_gc_enabled",
            "od_keep_generations",
            "reach_keep_generations",
            "gc_batch_size",
            "cache_retain_days",
            "cache_max_mb",
            "offline",
            "auto_update",
        ):
            add(f"{key}: {getattr(self.settings, key, 'n/a')}")
        add("")
        add("-- 配置文件 --")
        try:
            cfg = appconfig.load()
            for k, v in cfg.items():
                # 只留路径类与开关，避免把任何潜在敏感值带出去
                if k in ("data_dir", "auto_update", "offline"):
                    add(f"{k}: {v}")
        except Exception as exc:  # noqa: BLE001
            add(f"读取失败: {exc}")
        add("")
        add("-- 日志尾部 --")
        # 打包后无控制台时 logging 写的是 console.log（launcher 的 ensure_console_streams），
        # 开发/有控制台时是 app.log。两个都看，否则用户导出的诊断文件永远没有日志。
        log_file = None
        for cand in (appconfig.config_dir() / "app.log", appconfig.config_dir() / "console.log"):
            if cand.exists() and cand.stat().st_size:
                log_file = cand
                break
        if log_file is not None:
            try:
                add(f"（来源：{log_file.name}）")
                tail = log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
                lines.extend(tail)
            except Exception as exc:  # noqa: BLE001
                add(f"读取日志失败: {exc}")
        else:
            add("（无日志文件：开发模式下日志只输出到控制台）")

        out = data_dir / f"diagnostics-{time.strftime('%Y%m%d-%H%M%S')}.txt"
        out.write_text("\n".join(lines), encoding="utf-8")
        log.info("已导出诊断文件 %s", out)
        return {"ok": True, "path": str(out)}

    # ---------------------------------------------------------------- #
    def update(self, payload: dict) -> dict:
        result: dict = {"ok": True, "restart_required": False}

        new_dir_raw = payload.get("data_dir")
        if new_dir_raw:
            new_dir = _normalize_dir(new_dir_raw)
            old_dir = Path(self.settings.user_data_dir)
            if new_dir != old_dir:
                self._migrate(old_dir, new_dir)
                result["restart_required"] = True
                result["data_dir"] = str(new_dir)

        # 开关类可以热生效
        cfg = appconfig.load()
        if "auto_update" in payload:
            cfg["auto_update"] = bool(payload["auto_update"])
            self.settings.auto_update = cfg["auto_update"]
        if "offline" in payload:
            cfg["offline"] = bool(payload["offline"])
            self.settings.offline = cfg["offline"]
        if new_dir_raw:
            cfg["data_dir"] = str(new_dir)
        appconfig.save(cfg)

        return result

    # ---------------------------------------------------------------- #
    def _migrate(self, old_dir: Path, new_dir: Path) -> None:
        log.info("迁移数据目录 %s -> %s", old_dir, new_dir)
        new_dir.mkdir(parents=True, exist_ok=True)
        if not os.access(new_dir, os.W_OK):
            raise BadRequest("目标目录不可写，请换一个位置")

        # 关掉数据库，释放文件锁，否则 Windows 上 move 会失败
        self.cache.close()

        moved = 0
        for name in OWNED:
            src = old_dir / name
            if src.exists():
                shutil.move(str(src), str(new_dir / name))
                moved += 1
        for name in OWNED_DIRS:
            src = old_dir / name
            if src.is_dir():
                shutil.move(str(src), str(new_dir / name))
                moved += 1

        # 不留痕迹：源目录里已经没有我们管理的文件了，空的就删掉
        try:
            old_dir.rmdir()
        except OSError:
            pass  # 还有用户自己的文件就保留目录，只不残留我们的东西

        # 迁移后立刻把连接切到新库：只关不开会让 current()/设置页/查询在
        # 用户点「重启」之前全部报数据库已关闭（前端保存后马上 GET /api/settings 就撞上）。
        self.settings.user_data_dir = new_dir
        self.settings.db_path = new_dir / "passenger.db"
        self.cache = CacheRepo(self.settings.db_path)

        log.info("迁移完成，%d 项已移走", moved)

    # ---------------------------------------------------------------- #
    def restart(self) -> dict:
        """写个脚本，等本进程退出后重新拉起（迁移/换目录后需要）。"""
        if not getattr(sys, "frozen", False):
            raise BadRequest("开发模式下不自动重启，请手动重启")
        exe = Path(sys.executable)
        script = appconfig.config_dir() / "restart.bat"
        script.write_text(
            "@echo off\r\n"
            ":wait\r\n"
            f'tasklist /fi "IMAGENAME eq {exe.name}" | find /i "{exe.name}" >nul\r\n'
            "if not errorlevel 1 (\r\n  timeout /t 1 >nul\r\n  goto wait\r\n)\r\n"
            f'start "" "{exe}"\r\n'
            "del \"%~f0\"\r\n",
            encoding="gbk",
        )
        subprocess.Popen(
            ["cmd", "/c", str(script)],
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            close_fds=True,
            cwd=str(exe.parent),
        )
        threading.Timer(1.5, lambda: os._exit(0)).start()
        return {"ok": True, "restarting": True}


def _normalize_dir(raw: str) -> Path:
    path = Path(raw.strip())
    if not path.is_absolute():
        raise BadRequest("数据目录必须是绝对路径")
    if path.exists() and not path.is_dir():
        raise BadRequest("目标路径已存在且不是目录")
    # 拒绝一些明显危险的位置
    if path in (Path("C:\\"), Path("/")):
        raise BadRequest("不能把数据目录设到磁盘根目录")
    return path


def _db_size(path: Path) -> int:
    total = 0
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(path) + suffix)
        if p.exists():
            total += p.stat().st_size
    return total
