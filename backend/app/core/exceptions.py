# -*- coding: utf-8 -*-
"""业务异常与全局异常处理器。

约定：业务代码只抛 AppError 及其子类，不写裸 HTTPException；
全局处理器统一转成 {code, message, data, trace_id}，并保证不向前端泄漏堆栈。
"""
from __future__ import annotations

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import get_logger
from app.core.response import (
    CODE_BUSINESS_RULE,
    CODE_CONFLICT,
    CODE_FORBIDDEN,
    CODE_INTERNAL,
    CODE_LLM_FAILED,
    CODE_NOT_FOUND,
    CODE_PARAM_INVALID,
    CODE_RETRIEVAL_UNAVAILABLE,
    CODE_UNAUTHORIZED,
    fail,
)

logger = get_logger(__name__)


class AppError(Exception):
    """业务异常基类。"""

    code: int = CODE_INTERNAL
    http_status: int = status.HTTP_400_BAD_REQUEST

    def __init__(self, message: str = "", data=None, code: int | None = None):
        self.message = message
        self.data = data
        if code is not None:
            self.code = code
        super().__init__(message)


class ParamError(AppError):
    code = CODE_PARAM_INVALID
    http_status = status.HTTP_400_BAD_REQUEST


class UnauthorizedError(AppError):
    code = CODE_UNAUTHORIZED
    http_status = status.HTTP_401_UNAUTHORIZED


class ForbiddenError(AppError):
    code = CODE_FORBIDDEN
    http_status = status.HTTP_403_FORBIDDEN


class NotFoundError(AppError):
    code = CODE_NOT_FOUND
    http_status = status.HTTP_404_NOT_FOUND


class ConflictError(AppError):
    code = CODE_CONFLICT
    http_status = status.HTTP_409_CONFLICT


class BusinessRuleError(AppError):
    code = CODE_BUSINESS_RULE
    http_status = 422  # 语义错误（不是语法错误），前端按业务提示处理


class LLMError(AppError):
    code = CODE_LLM_FAILED
    http_status = status.HTTP_502_BAD_GATEWAY


class RetrievalUnavailableError(AppError):
    code = CODE_RETRIEVAL_UNAVAILABLE
    http_status = status.HTTP_503_SERVICE_UNAVAILABLE


def register_exception_handlers(app: FastAPI) -> None:
    """把全部异常收敛到统一响应。"""

    @app.exception_handler(AppError)
    async def _app_error_handler(request: Request, exc: AppError):
        logger.warning("业务异常 %s %s -> %s(%s)", request.method, request.url.path, exc.message, exc.code)
        return JSONResponse(status_code=exc.http_status, content=fail(exc.code, exc.message, exc.data))

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(request: Request, exc: RequestValidationError):
        # 只回传字段名与原因，不回传原始输入（避免敏感信息落前端日志）
        details = [
            {
                "field": ".".join(str(x) for x in err.get("loc", []) if x != "body"),
                "reason": err.get("msg", ""),
            }
            for err in exc.errors()
        ]
        logger.info("参数校验失败 %s %s -> %s", request.method, request.url.path, details)
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content=fail(CODE_PARAM_INVALID, "参数校验失败", details),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_handler(request: Request, exc: StarletteHTTPException):
        mapping = {
            401: CODE_UNAUTHORIZED,
            403: CODE_FORBIDDEN,
            404: CODE_NOT_FOUND,
        }
        code = mapping.get(exc.status_code, CODE_INTERNAL if exc.status_code >= 500 else CODE_BUSINESS_RULE)
        return JSONResponse(status_code=exc.status_code, content=fail(code, str(exc.detail)))

    @app.exception_handler(Exception)
    async def _unhandled_handler(request: Request, exc: Exception):
        # 堆栈只进日志，不进响应
        logger.exception("未捕获异常 %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=fail(CODE_INTERNAL, "服务器内部错误"),
        )
