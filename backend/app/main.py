# -*- coding: utf-8 -*-
"""应用入口。

启动：cd backend && .venv/Scripts/python -m uvicorn app.main:app --reload --port 8000
文档：http://127.0.0.1:8000/docs
"""
from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse

from app.api.v1 import api_router
from app.core.config import settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import get_logger, set_trace_id, setup_logging

logger = get_logger(__name__)

_TRACE_HEADER = "X-Trace-Id"


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    settings.ensure_dirs()

    logger.info("=" * 68)
    logger.info("%s v%s 启动中", settings.APP_NAME, settings.APP_VERSION)
    logger.info("数据库：%s", "SQLite" if settings.is_sqlite else "MySQL")
    if settings.JWT_SECRET == "dev-only-change-me-in-production":
        logger.warning("JWT_SECRET 仍是默认值，仅供本地开发；部署前必须在 .env 中替换为随机密钥")
    if not settings.LLM_API_KEY:
        logger.warning("未配置 LLM_API_KEY：审查接口会如实拒绝，不会输出无依据的占位报告")

    if settings.WARMUP_RAG:
        from app.services import review_service

        info = review_service.warmup()
        logger.info("知识库预热：%s", info)

    logger.info("接口前缀：%s  文档：/docs", settings.API_V1_PREFIX)
    logger.info("=" * 68)

    yield

    logger.info("服务停止")


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description="面向中小企业的合同智能审查系统 —— 后端接口",
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[_TRACE_HEADER],
    )

    @app.middleware("http")
    async def _trace_middleware(request: Request, call_next):
        """为每个请求生成 trace_id，并记录慢请求。"""
        trace_id = request.headers.get(_TRACE_HEADER) or set_trace_id()
        set_trace_id(trace_id)
        started = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        response.headers[_TRACE_HEADER] = trace_id
        if elapsed_ms >= settings.SLOW_REQUEST_MS:
            logger.warning("慢请求 %s %s 耗时 %sms", request.method, request.url.path, elapsed_ms)
        else:
            logger.info("%s %s -> %s (%sms)", request.method, request.url.path, response.status_code, elapsed_ms)
        return response

    register_exception_handlers(app)
    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    @app.get("/", include_in_schema=False)
    def _root():
        return RedirectResponse(url="/docs")

    return app


app = create_app()
