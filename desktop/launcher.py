"""桌面入口：本地起一个只监听回环的 HTTP 服务，再用原生窗口加载它。

为什么这样做而不是把后端塞进 UI 线程：
  * 抓取与聚合都是长任务，UI 线程一旦阻塞就是"假死"
  * 前后端分离后，将来做移动端 / Web 版可以直接复用同一套 API
"""

from __future__ import annotations

import logging
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

APP_TITLE = "高铁旅人 · The Passenger"

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger("launcher")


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
    from app.main import app
    import uvicorn

    port = free_port()
    if "--serve" in sys.argv:
        if "--port" in sys.argv:
            try:
                port = int(sys.argv[sys.argv.index("--port") + 1])
            except (ValueError, IndexError):
                pass
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)

    # 冒烟测试用：只起服务不开窗口
    if "--serve" in sys.argv:
        log.info("以纯服务模式启动：http://127.0.0.1:%d/", port)
        server.run()
        return 0

    thread = threading.Thread(target=server.run, name="uvicorn", daemon=True)
    thread.start()

    url = f"http://127.0.0.1:{port}/"
    if not wait_ready(port):
        log.error("本地服务启动失败")
        return 1
    log.info("本地服务已就绪：%s", url)

    try:
        import webview

        window = webview.create_window(
            APP_TITLE,
            url,
            width=1360,
            height=880,
            min_size=(1080, 700),
            background_color="#f7f3ec",
            text_select=True,
        )
        webview.start()
        _ = window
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
    sys.exit(main())
