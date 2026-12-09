"""带节流的 12306 查询客户端。

12306 的拦截是 IP 级的：连续高速查询后会 302 到 error.html，换新 Cookie 也无效。
因此这里的节流不是"锦上添花"，而是产品能否长期可用的前提：

  1. 令牌桶（默认 0.8 次/秒）+ 随机抖动
  2. 占空比：每查 25 条主动歇 25 秒，模拟真人浏览的间歇
  3. 命中拦截后先长睡重试一次，仍失败才熔断 30 分钟
  4. 并发闸门，避免瞬时并行
"""

from __future__ import annotations

import asyncio
import logging
import random
import time

import httpx

from app.core.config import Settings
from app.core.errors import BudgetExhausted, UpstreamBlocked, UpstreamError
from app.crawler.session import BASE, TwelveSession, _EndpointStale, _to_path, classify_response

log = logging.getLogger(__name__)


class PacedLimiter:
    """令牌桶 + 占空比：既控制瞬时速率，也控制持续负载。"""

    def __init__(self, rate_per_sec: float, burst: int, pause_seconds: float):
        self._interval = 1.0 / max(rate_per_sec, 0.1)
        self._next_at = 0.0
        self._lock = asyncio.Lock()
        self._burst = max(burst, 1)
        self._pause = pause_seconds
        self._count = 0
        # 正在从容休息的截止时刻（monotonic），供进度上报判断"为什么没动静"
        self._pause_until = 0.0

    async def acquire(self) -> None:
        pause = 0.0
        async with self._lock:
            now = time.monotonic()
            start_at = max(now, self._next_at)
            wait = max(0.0, start_at - now)
            self._next_at = start_at + self._interval * random.uniform(0.85, 1.35)
            self._count += 1
            if self._pause > 0 and self._count % self._burst == 0:
                pause = self._pause * random.uniform(0.8, 1.4)
                self._next_at += pause
        if wait > 0:
            await asyncio.sleep(wait)
        if pause > 0:
            log.info("占空比休息 %.0fs", pause)
            self._pause_until = time.monotonic() + pause
            try:
                await asyncio.sleep(pause)
            finally:
                self._pause_until = 0.0

    def state(self) -> dict:
        """给进度上报用：当前是不是在主动休息、还剩多久。"""
        left = max(0.0, self._pause_until - time.monotonic())
        return {"pausing": left > 0.3, "pause_left": round(left, 1)}


class TwelveClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.session = TwelveSession(timeout=settings.request_timeout)
        self.limiter = PacedLimiter(
            settings.rate_per_sec, settings.burst_size, settings.pause_seconds
        )
        self._sem = asyncio.Semaphore(settings.max_concurrency)
        self._consecutive_failures = 0
        self._blocked_until = 0.0
        self._strikes = 0
        self._sent = 0
        self.stats = {"ok": 0, "empty": 0, "error": 0, "blocked": 0}

    @property
    def sent(self) -> int:
        return self._sent

    # ---------------------------------------------------------------- #
    @property
    def blocked(self) -> bool:
        return time.monotonic() < self._blocked_until

    def _trip(self, reason: str) -> None:
        self._blocked_until = time.monotonic() + self.settings.cooldown_seconds
        self.stats["blocked"] += 1
        log.warning("熔断触发：%s，冷却 %ss", reason, self.settings.cooldown_seconds)

    # ---------------------------------------------------------------- #
    async def fetch_od(self, from_code: str, to_code: str, date: str) -> list[str]:
        if self.blocked:
            raise UpstreamBlocked("处于冷却期，暂停查询")
        if self.settings.max_requests_per_run and self._sent >= self.settings.max_requests_per_run:
            raise BudgetExhausted(f"已达到本轮上限 {self.settings.max_requests_per_run} 次")

        params = {
            "leftTicketDTO.train_date": date,
            "leftTicketDTO.from_station": from_code,
            "leftTicketDTO.to_station": to_code,
            "purpose_codes": "ADULT",
        }

        last_error: Exception | None = None
        for attempt in range(self.settings.max_retries + 1):
            async with self._sem:
                await self.limiter.acquire()
                self._sent += 1
                try:
                    return await self._do_query(params)
                except _EndpointStale as stale:
                    log.info("端点变更 → %s", stale.new_url)
                    self.session._endpoint = _to_path(stale.new_url)
                    last_error = stale
                except UpstreamBlocked as exc:
                    self._strikes += 1
                    if self._strikes <= self.settings.block_retries:
                        cool = self.settings.block_cooldown_seconds * self._strikes
                        log.warning("疑似拦截（第 %d 次），休息 %ss 后重试", self._strikes, cool)
                        await self.session.close()
                        self.session._client = None
                        await asyncio.sleep(cool)
                        await self.session.warmup()
                        last_error = exc
                        continue
                    self._trip(str(exc))
                    raise
                except (UpstreamError, httpx.HTTPError) as exc:
                    last_error = exc
                    self._consecutive_failures += 1
                    if self._consecutive_failures >= 8:
                        self._trip("连续失败 8 次")
                        raise UpstreamBlocked("连续失败，暂停查询") from exc
            if attempt < self.settings.max_retries:
                await asyncio.sleep(min(0.8 * (2**attempt), 6.0) * random.uniform(0.8, 1.2))

        self.stats["error"] += 1
        raise UpstreamError(f"查询 {from_code}->{to_code} 失败: {last_error}")

    async def _do_query(self, params: dict) -> list[str]:
        await self.session.ensure()
        endpoint = await self.session.endpoint(params)
        cli = await self.session.client()
        resp = await cli.get(f"{BASE}{endpoint}", params=params)
        doc = classify_response(resp)

        # 成功一次就把"拦截计数"清零，避免历史挫折累积成永久熔断
        self._strikes = 0
        self._consecutive_failures = 0

        data = doc.get("data")
        if data is None:
            self.stats["empty"] += 1
            return []
        result = data.get("result") or []
        self.stats["ok"] += 1
        return result

    async def close(self) -> None:
        await self.session.close()
