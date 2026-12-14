# -*- coding: utf-8 -*-
"""统一响应结构与业务错误码。

前端拦截器只认这一套结构，避免每个页面各写一套成败判断。
    {"code": 0, "message": "ok", "data": {...}, "trace_id": "..."}
"""
from __future__ import annotations

from typing import Any, Generic, Optional, TypeVar

from pydantic import BaseModel, Field

from app.core.logging import get_trace_id

T = TypeVar("T")

# ---------------- 错误码 ----------------
CODE_OK = 0
CODE_PARAM_INVALID = 40001
CODE_UNAUTHORIZED = 40101
CODE_FORBIDDEN = 40301
CODE_NOT_FOUND = 40401
CODE_CONFLICT = 40901
CODE_BUSINESS_RULE = 42201
CODE_LLM_FAILED = 50001
CODE_RETRIEVAL_UNAVAILABLE = 50002
CODE_INTERNAL = 50000

CODE_MESSAGE = {
    CODE_OK: "ok",
    CODE_PARAM_INVALID: "参数校验失败",
    CODE_UNAUTHORIZED: "未登录或登录已过期",
    CODE_FORBIDDEN: "权限不足",
    CODE_NOT_FOUND: "资源不存在",
    CODE_CONFLICT: "资源冲突",
    CODE_BUSINESS_RULE: "业务规则不满足",
    CODE_LLM_FAILED: "模型调用失败，请稍后重试",
    CODE_RETRIEVAL_UNAVAILABLE: "检索服务不可用",
    CODE_INTERNAL: "服务器内部错误",
}


class ApiResponse(BaseModel, Generic[T]):
    """统一响应体。"""

    code: int = Field(CODE_OK, description="0 表示成功，非 0 见错误码表")
    message: str = Field("ok", description="提示信息")
    data: Optional[T] = Field(None, description="业务数据")
    trace_id: str = Field(default_factory=get_trace_id, description="全链路追踪标识")


class PageData(BaseModel, Generic[T]):
    """分页数据体。"""

    total: int = 0
    page: int = 1
    page_size: int = 10
    items: list[T] = Field(default_factory=list)


def ok(data: Any = None, message: str = "ok") -> dict:
    """成功响应（直接返回 dict，交由 FastAPI 序列化）。"""
    return {"code": CODE_OK, "message": message, "data": data, "trace_id": get_trace_id()}


def fail(code: int, message: str = "", data: Any = None) -> dict:
    return {
        "code": code,
        "message": message or CODE_MESSAGE.get(code, "未知错误"),
        "data": data,
        "trace_id": get_trace_id(),
    }


def page(items: list, total: int, page_no: int, page_size: int) -> dict:
    return {"total": total, "page": page_no, "page_size": page_size, "items": items}
