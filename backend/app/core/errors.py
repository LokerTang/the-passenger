"""类型化错误体系：对外只暴露规范化结构，绝不泄漏堆栈与内部细节。"""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    code: str = "internal_error"
    http_status: int = 500
    user_message: str = "服务内部错误"

    def __init__(self, detail: str = "", *, user_message: str | None = None, extra: dict[str, Any] | None = None):
        super().__init__(detail or self.user_message)
        self.detail = detail
        if user_message:
            self.user_message = user_message
        self.extra = extra or {}

    def to_payload(self, request_id: str) -> dict[str, Any]:
        payload = {"error": {"code": self.code, "message": self.user_message, "request_id": request_id}}
        if self.extra:
            payload["error"]["meta"] = self.extra
        return payload


class BadRequest(AppError):
    code = "bad_request"
    http_status = 400
    user_message = "请求参数不合法"


class NotFound(AppError):
    code = "not_found"
    http_status = 404
    user_message = "没有找到对应数据"


class DatasetError(AppError):
    code = "dataset_unavailable"
    http_status = 500
    user_message = "本地车站数据集缺失或损坏，请重新安装"


class UpstreamBlocked(AppError):
    """被 12306 风控拦截：必须立刻熔断，而不是继续重试。"""

    code = "upstream_blocked"
    http_status = 503
    user_message = "查询频率触发了 12306 的访问限制，请稍后再试"


class UpstreamError(AppError):
    code = "upstream_error"
    http_status = 502
    user_message = "12306 暂时无法访问，请稍后重试"


class UpstreamChanged(AppError):
    """接口结构发生变化（字段数/格式不符），需要更新解析器。"""

    code = "upstream_schema_changed"
    http_status = 502
    user_message = "12306 返回的数据结构发生变化，请更新程序"


class BudgetExhausted(AppError):
    """本轮请求预算用尽：主动收工，而不是撞到风控再停。

    有了这条，一次运行能发出的请求数是硬上限，可以安全地"跑一轮、歇一会儿、再跑一轮"。
    """

    code = "budget_exhausted"
    http_status = 200
    user_message = "本轮抓取预算已用完，可稍后继续（已获取的数据已保存）"
