# -*- coding: utf-8 -*-
"""Celery 任务定义。

任务体只做一件事：把 ``review_service.run_task_entry`` 包一层。
解析、检索、审查、落库全部留在原来的 service 里——worker 进程能跑，
线程池也能跑，一份代码。

注意 worker 需要自己建数据库会话：任务体内部用 SessionLocal，
不依赖 FastAPI 的请求级会话，否则 worker 一启动就会带着空会话。
"""
from __future__ import annotations

from app.core.logging import get_logger
from app.tasks.celery_app import celery_app

logger = get_logger(__name__)


@celery_app.task(name="review.run", bind=True, max_retries=0)
def run_review_task(self, task_id: int, doc_text: str, our_role: str, focus: str) -> str:
    """执行一次合同审查。

    故意不加自动重试：审查失败的原因通常是模型/检索不可用，
    盲目重试只会把同一个错误刷三遍，还会让用户多等三个超时周期。
    失败信息已经由任务体写进 biz_review_task.error_msg，用户能看到原因。
    """
    from app.services import review_service

    logger.info("worker 开始执行审查任务 %s（celery id=%s）", task_id, self.request.id)
    review_service.run_task_entry(task_id, doc_text, our_role, focus)
    logger.info("worker 完成审查任务 %s", task_id)
    return "ok"
