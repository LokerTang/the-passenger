"""桌面端启动不能被缓存维护（过期清理 / 大库 VACUUM）卡住。

v0.6.3 事故：用户库超过 400 MB 后每次启动同步执行 VACUUM；正好撞上每小时抓取
任务写库，VACUUM/checkpoint 拿不到锁，旧循环按体积没降反复删+重建 400 MB 库，
桌面端 40 秒都等不到本地服务就绪，双击直接报「本地服务启动失败」。
"""
from __future__ import annotations

import threading
import time

from app.main import start_cache_maintenance


class _SlowCache:
    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.calls: list[tuple[str, int]] = []

    def purge_expired(self, keep_days: int) -> int:
        self.calls.append(("purge", keep_days))
        self.started.set()
        self.release.wait(3)
        return 2

    def enforce_size_limit(self, max_mb: int) -> int:
        self.calls.append(("trim", max_mb))
        return 1


def test_start_cache_maintenance_returns_immediately_and_runs_in_background():
    cache = _SlowCache()
    t0 = time.time()
    thread = start_cache_maintenance(cache, 21, 1024)  # type: ignore[arg-type]
    elapsed = time.time() - t0
    assert elapsed < 0.2, f"启动路径不能等维护完成，实际阻塞 {elapsed:.2f}s"
    assert thread.daemon is True
    assert cache.started.wait(1), "后台线程应立即开始维护"
    cache.release.set()
    thread.join(timeout=2)
    assert not thread.is_alive()
    assert [name for name, _ in cache.calls] == ["purge", "trim"]
    assert cache.calls == [("purge", 21), ("trim", 1024)]
