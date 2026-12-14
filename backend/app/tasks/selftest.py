# -*- coding: utf-8 -*-
"""运维自检任务：确认 worker 在线、broker 通路正常。

用法（接口进程或任意能读配置的进程里）：

    from app.tasks.selftest import ping
    ping.delay(41).get(timeout=5)   # 返回 42 说明 broker → worker → backend 全通

不落到业务表，也不调用模型，专门用来排查「任务提交了但没人执行」这类问题。
"""
from __future__ import annotations

import os
import socket
import time

from app.tasks.celery_app import celery_app


@celery_app.task(name="system.ping")
def ping(x: int = 1) -> int:
    return x + 1


@celery_app.task(name="system.whoami")
def whoami() -> dict:
    """返回执行该任务的 worker 身份，用于确认任务确实跑在独立进程里。"""
    return {
        "pid": os.getpid(),
        "hostname": socket.gethostname(),
        "ts": int(time.time()),
    }
