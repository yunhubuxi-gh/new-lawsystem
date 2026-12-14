# -*- coding: utf-8 -*-
"""操作审计：把关键动作写进 sys_operation_log。

写日志失败绝不影响主流程——审计是旁路，不是业务前置条件。
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.sys import SysOperationLog

logger = get_logger(__name__)

OP_LOGIN = "LOGIN"
OP_LOGOUT = "LOGOUT"
OP_REGISTER = "REGISTER"
OP_REVIEW_SUBMIT = "REVIEW_SUBMIT"
OP_REVIEW_DELETE = "REVIEW_DELETE"
OP_EXPORT = "EXPORT"
OP_KB_INGEST = "KB_INGEST"
OP_ADMIN_USER = "ADMIN_USER"


def log_operation(
    db: Session,
    operation: str,
    user_id: Optional[int] = None,
    target_type: Optional[str] = None,
    target_id: Optional[int] = None,
    detail: str = "",
    ip: str = "",
    user_agent: str = "",
) -> None:
    try:
        db.add(
            SysOperationLog(
                user_id=user_id,
                operation=operation,
                target_type=target_type,
                target_id=target_id,
                detail=(detail or "")[:500],
                ip=(ip or "")[:50],
                user_agent=(user_agent or "")[:255],
            )
        )
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.warning("写入操作日志失败：%s", operation, exc_info=True)
