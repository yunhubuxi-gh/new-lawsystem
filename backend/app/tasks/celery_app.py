# -*- coding: utf-8 -*-
"""Celery 应用实例。

设计原则：**Celery 是可选的执行后端，不是必需依赖**。

- ``CELERY_BROKER_URL`` 为空时（默认），审查任务仍走进程内线程池，
  一条命令就能起服务，答辩现场不依赖任何外部中间件；
- 配了 broker 之后，接口进程只负责投递，真正的审查在独立 worker 进程里跑，
  接口重启、worker 扩容都不影响在跑的任务。

两种模式共用同一个任务体 ``review_service.run_task_entry``，
所以「线程池能跑通」和「Celery 能跑通」在业务代码上是同一份逻辑，不存在两套实现漂移。
"""
from __future__ import annotations

from celery import Celery

from app.core.config import settings


def make_celery() -> Celery:
    app = Celery(
        "legal_review",
        broker=settings.CELERY_BROKER_URL or None,
        backend=settings.CELERY_RESULT_BACKEND or None,
        include=["app.tasks.review_tasks", "app.tasks.selftest"],
    )
    conf = {
        "task_serializer": "json",
        "result_serializer": "json",
        "accept_content": ["json"],
        "timezone": "Asia/Shanghai",
        "enable_utc": False,
        "task_soft_time_limit": settings.CELERY_TASK_SOFT_TIME_LIMIT,
        "task_time_limit": settings.CELERY_TASK_TIME_LIMIT,
        "worker_concurrency": settings.CELERY_WORKER_CONCURRENCY,
        # 审查是 10 秒级长任务：预取会让人误以为"任务没开始"，关掉预取更直观
        "worker_prefetch_multiplier": 1,
        # worker 被 kill 时任务回到队列，不静默丢失
        "task_acks_late": True,
        "task_track_started": True,
        "broker_connection_retry_on_startup": True,
    }
    if not settings.CELERY_RESULT_BACKEND:
        # 不配 backend 时不存结果：任务状态本来就写在 biz_review_task 表里
        conf["task_ignore_result"] = True
    app.conf.update(conf)
    return app


celery_app = make_celery()


def celery_enabled() -> bool:
    """是否启用独立 worker。"""
    return bool(settings.CELERY_BROKER_URL)
