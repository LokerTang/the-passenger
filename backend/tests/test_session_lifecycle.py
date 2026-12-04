"""会话生命周期测试。

这里守的是一个真实踩过的坑：会话到期续期时漏了 await，
导致超过 20 分钟后**每一次查询都静默失败**，表现为"所有站点都没有高铁"。
"""

from __future__ import annotations

import asyncio
import time

from app.crawler.session import TwelveSession


class DummyClient:
    def __init__(self) -> None:
        self.closed = False

    @property
    def is_closed(self) -> bool:
        return self.closed

    async def aclose(self) -> None:
        self.closed = True


def test_ensure_rolls_over_aged_session():
    session = TwelveSession()
    session._client = DummyClient()
    session._born_at = time.monotonic() - session.SESSION_TTL - 1

    warmed: list[int] = []

    async def fake_warmup() -> None:
        warmed.append(1)

    session.warmup = fake_warmup  # type: ignore[assignment]

    asyncio.run(session.ensure())

    assert warmed == [1], "会话老化时必须重新预热"
    assert session._client is None


def test_ensure_keeps_fresh_session():
    session = TwelveSession()
    dummy = DummyClient()
    session._client = dummy
    session._born_at = time.monotonic()

    warmed: list[int] = []

    async def fake_warmup() -> None:
        warmed.append(1)

    session.warmup = fake_warmup  # type: ignore[assignment]

    asyncio.run(session.ensure())

    assert warmed == [], "未老化时不应重新预热"
    assert dummy.closed is False
