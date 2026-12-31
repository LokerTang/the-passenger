"""桌面端启动不能被缓存维护卡住；启动后台改为「按代清理」，不再做日期 TTL/VACUUM。

v0.6.3 事故：用户库超过 400 MB 后每次启动同步执行 VACUUM；正好撞上每小时抓取
任务写库，VACUUM/checkpoint 拿不到锁，旧循环按体积没降反复删+重建 400 MB 库，
桌面端 40 秒都等不到本地服务就绪，双击直接报「本地服务启动失败」。
"""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from app.main import start_cache_maintenance


class _SlowCache:
    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.gc_event = threading.Event()
        self.calls: list[dict] = []

    def gc_old_generations(self, **kwargs) -> dict:
        self.calls.append(kwargs)
        self.started.set()
        self.release.wait(3)
        return {"od_deleted": 2, "reach_deleted": 1, "od_remaining": 5, "reach_remaining": 3}


def _settings(**overrides) -> SimpleNamespace:
    base = dict(
        cache_gc_enabled=True,
        od_keep_generations=1,
        reach_keep_generations=1,
        gc_batch_size=500,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_start_cache_maintenance_is_background_and_uses_generation_gc():
    cache = _SlowCache()
    stop = threading.Event()
    t0 = time.time()
    thread = start_cache_maintenance(
        cache, _settings(), startup_delay=0.0, debounce=0.01, stop_event=stop
    )
    assert time.time() - t0 < 0.2, "启动路径不能等 GC 完成"
    assert thread.daemon is True
    assert cache.started.wait(1), "启动后台应执行按代清理"
    assert cache.calls[0] == {"od_keep": 1, "reach_keep": 1, "batch": 500}
    cache.release.set()

    # 写入事件（put_od/put_reach 会 set gc_event）触发防抖后再清理
    cache.started.clear()
    cache.gc_event.set()
    assert cache.started.wait(2), "写入后后台应再次清理"
    assert len(cache.calls) >= 2
    cache.release.set()
    stop.set()
    thread.join(timeout=2)
    assert not thread.is_alive()


def test_start_cache_maintenance_respects_disable_switch():
    cache = _SlowCache()
    stop = threading.Event()
    thread = start_cache_maintenance(
        cache, _settings(cache_gc_enabled=False), startup_delay=0.0, stop_event=stop
    )
    time.sleep(0.2)
    assert cache.calls == [], "关闭开关后不应清理"
    stop.set()
    thread.join(timeout=2)
