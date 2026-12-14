# -*- coding: utf-8 -*-
"""异步任务层。

当前实现：审查任务由 `services.review_service` 内的线程池执行（并发 2，
原因是本地嵌入模型占内存，并发过高会 OOM）。

为什么先不上 Celery：Celery 必须有消息中间件，而本机未部署 Redis；
业务代码不应该因为少一个中间件就起不来。这里预留了 Celery 应用工厂，
配置 REDIS_URL 后即可切换，切换点在 `TASK_EXECUTOR` 配置项：

    TASK_EXECUTOR=auto     # 有 Redis 走 Celery，没有走线程池（默认）
    TASK_EXECUTOR=thread   # 强制线程池（本地调试）
    TASK_EXECUTOR=celery   # 强制 Celery（生产）

下一阶段会把 review_service 的任务投递改为统一走 `submit_review_job()`，
届时接口层不需要任何改动。
"""
from __future__ import annotations

from typing import Any


def celery_available() -> bool:
    """是否具备运行 Celery 的条件（装了 celery 且配置了 broker）。"""
    from app.core.config import settings

    broker = settings.CELERY_BROKER_URL or settings.REDIS_URL
    if not broker:
        return False
    try:
        import celery  # noqa: F401
    except ImportError:
        return False
    return True


def create_celery_app() -> Any:
    """构建 Celery 应用（仅在确实需要时调用，避免无 Redis 环境下报连接错误）。"""
    from celery import Celery

    from app.core.config import settings

    broker = settings.CELERY_BROKER_URL or settings.REDIS_URL
    backend = settings.CELERY_RESULT_BACKEND or broker

    app = Celery("legal_review", broker=broker, backend=backend)
    app.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="Asia/Shanghai",
        enable_utc=False,
        task_soft_time_limit=settings.CELERY_TASK_SOFT_TIME_LIMIT,
        task_time_limit=settings.CELERY_TASK_TIME_LIMIT,
        worker_concurrency=settings.CELERY_WORKER_CONCURRENCY,
        worker_prefetch_multiplier=1,
        task_acks_late=True,
    )
    return app


__all__ = ["celery_available", "create_celery_app"]
