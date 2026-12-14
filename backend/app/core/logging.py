# -*- coding: utf-8 -*-
"""结构化日志与全链路 trace_id。

要点（对应《改造实施方案》5.5 节）：
- trace_id 由中间件在请求入口生成，写入 contextvar，全链路任意位置可读；
- 日志格式：时间 | 级别 | trace_id | 模块 | 消息；
- RotatingFileHandler：单文件 10MB、保留 5 份，避免磁盘写满；
- 与原有 log_utils.py 并存，不替换、不改动原模块。
"""
from __future__ import annotations

import logging
import sys
import uuid
from contextvars import ContextVar
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

from app.core.config import settings

# 全链路追踪标识：中间件写入，日志过滤器读取
_trace_id_ctx: ContextVar[str] = ContextVar("trace_id", default="-")

LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(trace_id)s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def new_trace_id() -> str:
    return uuid.uuid4().hex


def set_trace_id(trace_id: Optional[str] = None) -> str:
    tid = trace_id or new_trace_id()
    _trace_id_ctx.set(tid)
    return tid


def get_trace_id() -> str:
    return _trace_id_ctx.get()


class TraceIdFilter(logging.Filter):
    """把 contextvar 里的 trace_id 注入每条日志记录。"""

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003
        record.trace_id = _trace_id_ctx.get()
        return True


_configured = False


def setup_logging() -> None:
    """初始化根日志（幂等，多次调用只生效一次）。"""
    global _configured
    if _configured:
        return

    log_dir = Path(settings.LOG_DIR)
    log_dir.mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)
    trace_filter = TraceIdFilter()

    root = logging.getLogger()
    root.setLevel(getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO))
    for h in list(root.handlers):
        root.removeHandler(h)

    # 控制台
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    console.addFilter(trace_filter)
    root.addHandler(console)

    # 文件轮转
    file_handler = RotatingFileHandler(
        filename=log_dir / "backend.log",
        maxBytes=settings.LOG_ROTATE_MAX_BYTES,
        backupCount=settings.LOG_ROTATE_BACKUP,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(trace_filter)
    root.addHandler(file_handler)

    # 降低第三方库噪声
    for noisy in ("uvicorn.access", "sqlalchemy.engine.Engine", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING if noisy != "uvicorn.access" else logging.INFO)

    _configured = True


def get_logger(name: str) -> logging.Logger:
    setup_logging()
    return logging.getLogger(name)
