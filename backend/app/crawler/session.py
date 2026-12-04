"""12306 会话管理：Cookie 预热、查询端点动态发现、会话老化自动续期。

为什么不能写死端点：
    /otn/leftTicket/query 如今只返回 {"c_url": "leftTicket/queryG"}，
    真实端点（queryG / queryZ / queryA ...）会随版本与灰度变化，必须每次会话探测一次。
"""

from __future__ import annotations

import json
import logging
import time

import httpx

from app.core.errors import UpstreamBlocked, UpstreamChanged, UpstreamError

log = logging.getLogger(__name__)

BASE = "https://kyfw.12306.cn"
DISCOVERY_PATH = "/otn/leftTicket/query"
# 已知出现过的端点（相对 /otn/），探测失败时按序兜底
FALLBACK_ENDPOINTS = ("leftTicket/queryG", "leftTicket/queryZ", "leftTicket/query", "leftTicket/queryA", "leftTicket/queryO")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Referer": f"{BASE}/otn/leftTicket/init",
    "X-Requested-With": "XMLHttpRequest",
}


class TwelveSession:
    """一个会话 = 一份 Cookie + 一个已确认的查询端点。"""

    # 会话最长寿命，到期主动换代，避免跑到一半过期
    SESSION_TTL = 20 * 60

    def __init__(self, timeout: float = 18.0):
        self._client: httpx.AsyncClient | None = None
        self._endpoint: str | None = None
        self._born_at: float = 0.0
        self._timeout = timeout

    async def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                headers=HEADERS,
                timeout=httpx.Timeout(self._timeout, connect=8.0),
                follow_redirects=False,
                limits=httpx.Limits(max_connections=4, max_keepalive_connections=4),
            )
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()

    # ---------------------------------------------------------------- #
    async def warmup(self) -> None:
        """访问首页与 checkUser，拿到 JSESSIONID 等 Cookie。"""
        cli = await self.client()
        try:
            await cli.get(f"{BASE}/otn/leftTicket/init?linktypeid=dc")
            await cli.get(f"{BASE}/otn/login/checkUser")
        except httpx.HTTPError as exc:
            raise UpstreamError(f"会话预热失败: {exc}") from exc
        self._born_at = time.monotonic()
        self._endpoint = None

    async def ensure(self) -> None:
        if self._client is None or self._client.is_closed or not self._born_at:
            await self.warmup()
            return
        if time.monotonic() - self._born_at > self.SESSION_TTL:
            log.info("会话老化，主动续期")
            cli = await self.client()  # 注意：client() 是协程，必须 await 后才能 aclose
            await cli.aclose()
            self._client = None
            await self.warmup()

    # ---------------------------------------------------------------- #
    async def endpoint(self, params: dict) -> str:
        """探测当前可用的查询端点。"""
        if self._endpoint:
            return self._endpoint
        await self.ensure()
        cli = await self.client()
        try:
            resp = await cli.get(f"{BASE}{DISCOVERY_PATH}", params=params)
            doc = resp.json()
        except (httpx.HTTPError, json.JSONDecodeError):
            self._endpoint = f"/otn/{FALLBACK_ENDPOINTS[0]}"
            log.warning("端点探测失败，先按 %s 兜底", self._endpoint)
            return self._endpoint

        if isinstance(doc, dict) and doc.get("c_url"):
            self._endpoint = _to_path(str(doc["c_url"]))
            log.info("查询端点已发现: %s", self._endpoint)
            return self._endpoint
        if isinstance(doc, dict) and doc.get("data"):
            # 少数情况下直接返回了数据，说明 /query 本身可用
            self._endpoint = DISCOVERY_PATH
            return self._endpoint
        raise UpstreamChanged("端点探测返回了未知结构")

    async def invalidate_endpoint(self) -> None:
        self._endpoint = None


def _to_path(c_url: str) -> str:
    """把 c_url（形如 leftTicket/queryG）统一成 /otn/... 形式的绝对路径。"""
    path = c_url.strip()
    if path.startswith("http"):
        path = "/" + path.split("/", 3)[-1]
    if not path.startswith("/"):
        path = f"/otn/{path}" if not path.startswith("otn/") else f"/{path}"
    return path


def classify_response(resp: httpx.Response) -> dict:
    """把 HTTP 响应归类：ok / retry / blocked / changed。"""
    if resp.status_code in (301, 302, 303, 307, 308):
        raise UpstreamBlocked(f"被重定向到 {resp.headers.get('location', '未知')}，疑似风控")
    if resp.status_code == 403:
        raise UpstreamBlocked("403 拒绝访问")
    if resp.status_code >= 500:
        raise UpstreamError(f"上游 {resp.status_code}")
    if resp.status_code != 200:
        raise UpstreamError(f"上游返回 {resp.status_code}")

    text = resp.text.strip()
    if not text:
        raise UpstreamError("上游返回空响应")
    if text.startswith("<"):
        raise UpstreamBlocked(f"上游返回 HTML：{text[:100]}")

    try:
        doc = json.loads(text)
    except json.JSONDecodeError as exc:
        raise UpstreamChanged(f"响应不是合法 JSON: {text[:80]}") from exc

    if not isinstance(doc, dict):
        raise UpstreamChanged("响应不是对象")

    if doc.get("c_url"):
        # 端点已失效，需要重新发现
        raise _EndpointStale(str(doc["c_url"]))

    if doc.get("status") is False:
        msgs = " ".join(doc.get("messages") or [])
        if any(k in msgs for k in ("验证", "频繁", "拒绝", "账号", "登录")):
            raise UpstreamBlocked(f"上游拒绝：{msgs[:60]}")
        raise UpstreamError(f"上游 status=false：{msgs[:60]}")

    return doc


class _EndpointStale(UpstreamError):
    """内部信号：拿到 c_url 说明端点变了。"""

    def __init__(self, new_url: str):
        super().__init__(f"端点已失效，应切换到 {new_url}")
        self.new_url = new_url
