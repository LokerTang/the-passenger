"""桌面入口：本地起一个只监听回环的 HTTP 服务，再用原生窗口加载它。

为什么这样做而不是把后端塞进 UI 线程：
  * 抓取与聚合都是长任务，UI 线程一旦阻塞就是"假死"
  * 前后端分离后，将来做移动端 / Web 版可以直接复用同一套 API

Windows 打包成无控制台程序后，双击启动时 sys.stdout / sys.stderr 都是 None。
任何往标准输出写日志的库都会当场崩（uvicorn 的默认 logging 配置就会），
所以这里第一件事是把标准流兜住，第二件事是让 uvicorn 别自己配日志。
"""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path

APP_TITLE = "高铁旅人 · The Passenger"


def _app_title() -> str:
    """标题里带上版本号——被问"你装的是哪个版本"时能一眼看出来。"""
    try:
        from app import __version__

        return f"{APP_TITLE} v{__version__}"
    except Exception:  # noqa: BLE001
        return APP_TITLE


def _window_geometry(desired_w: int, desired_h: int) -> tuple[int | None, int | None, int, int]:
    """按主屏工作区居中，并把尺寸夹进可见范围。

    pywebview 在不给 x/y 时交给系统决定位置，Windows 上会落在偏右下，
    1360×880 在 1366×768 这类笔记本屏上会有一截直接跑到屏幕外、连标题栏都够不着。
    这里显式算一次：取工作区（不含任务栏）→ 留边距 → 居中。
    """
    if sys.platform != "win32":
        return None, None, desired_w, desired_h
    try:
        import ctypes
        from ctypes import wintypes

        rect = wintypes.RECT()
        SPI_GETWORKAREA = 0x0030
        if not ctypes.windll.user32.SystemParametersInfoW(
            SPI_GETWORKAREA, 0, ctypes.byref(rect), 0
        ):
            return None, None, desired_w, desired_h

        left, top = rect.left, rect.top
        avail_w, avail_h = rect.right - rect.left, rect.bottom - rect.top
        margin = 64
        # 小屏上先保「完整可见」，再谈尺寸好看
        w = max(880, min(desired_w, avail_w - margin))
        h = max(600, min(desired_h, avail_h - margin))
        x = left + max(0, (avail_w - w) // 2)
        y = top + max(0, (avail_h - h) // 2)
        return x, y, w, h
    except Exception:  # noqa: BLE001
        return None, None, desired_w, desired_h


def _unblock_bundled_files() -> int:
    """解除浏览器下载压缩包解压后残留在文件上的 Zone.Identifier（Mark of the Web）。

    Windows 资源管理器解压浏览器下载的 zip 会给每个文件打上「来自 Internet」标记；
    .NET Framework 会拒绝从带此标记的路径加载 Python.Runtime.dll，表现为 pywebview
    报 `Failed to resolve Python.Runtime.Loader.Initialize ...`，应用随即退回默认浏览器
    打开（v0.6.4 用户实测）。进程启动、CLR 加载前把自身目录下文件的 ADS 标记清掉即可
    恢复原生窗口；清理失败不影响运行（最坏仍然回退浏览器）。
    """
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return 0
    root = Path(sys.executable).resolve().parent
    removed = 0
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            target = os.path.join(dirpath, name)
            try:
                os.remove(f"{target}:Zone.Identifier")
                removed += 1
            except OSError:
                pass
    return removed


def _bootstrap() -> None:
    backend = Path(__file__).resolve().parents[1] / "backend"
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))

    from app.core.logging import ensure_console_streams, setup_logging

    ensure_console_streams()  # 必须在任何日志输出之前
    setup_logging("INFO")


def _fatal(message: str) -> None:
    """窗口程序崩溃时用户什么都看不到，至少要弹个框。"""
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, message, f"{APP_TITLE} · 启动失败", 0x10)
    except Exception:  # noqa: BLE001
        pass


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_ready(port: int, timeout: float = 40.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.6):
                return True
        except OSError:
            time.sleep(0.25)
    return False


def main() -> int:
    import logging

    from app.main import app
    import uvicorn

    log = logging.getLogger("launcher")
    log.info("启动 %s", _app_title())

    port = free_port()
    if "--serve" in sys.argv and "--port" in sys.argv:
        try:
            port = int(sys.argv[sys.argv.index("--port") + 1])
        except (ValueError, IndexError):
            pass

    # log_config=None：日志交给 app.core.logging 统一处理，
    # 避免 uvicorn 走自己的 dictConfig（它会去碰 sys.stdout.isatty()）
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, access_log=False)
    server = uvicorn.Server(config)

    if "--serve" in sys.argv:
        log.info("以纯服务模式启动：http://127.0.0.1:%d/", port)
        server.run()
        return 0

    thread = threading.Thread(target=server.run, name="uvicorn", daemon=True)
    thread.start()

    url = f"http://127.0.0.1:{port}/"
    if not wait_ready(port):
        log.error("本地服务启动失败")
        _fatal("本地服务启动失败，请查看 %LOCALAPPDATA%\\ThePassenger\\console.log")
        return 1
    log.info("本地服务已就绪：%s", url)

    try:
        import webview

        win_x, win_y, win_w, win_h = _window_geometry(1360, 880)
        log.info("窗口位置 (%s, %s) 尺寸 %s×%s", win_x, win_y, win_w, win_h)
        webview.create_window(
            _app_title(),
            url,
            width=win_w,
            height=win_h,
            x=win_x,
            y=win_y,
            min_size=(880, 600),
            background_color="#f7f3ec",
            text_select=True,
        )
        webview.start()
    except Exception as exc:  # noqa: BLE001
        log.warning("原生窗口不可用（%s），改用默认浏览器打开", exc)
        webbrowser.open(url)
        try:
            while thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass

    server.should_exit = True
    thread.join(timeout=6)
    return 0


if __name__ == "__main__":
    try:
        unblocked = _unblock_bundled_files()
        _bootstrap()
        if unblocked:
            import logging

            logging.getLogger("launcher").info(
                "已解除 %d 个下载文件的网络来源锁定（Zone.Identifier）", unblocked
            )
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001
        detail = traceback.format_exc()
        try:
            import logging

            logging.getLogger("launcher").error("启动异常:\n%s", detail)
        except Exception:  # noqa: BLE001
            pass
        _fatal(
            "程序启动失败。\n\n详细信息已写入：\n%LOCALAPPDATA%\\ThePassenger\\console.log\n\n"
            + detail.strip().splitlines()[-1][:200]
        )
        sys.exit(1)
