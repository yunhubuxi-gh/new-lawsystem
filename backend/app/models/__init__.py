# -*- coding: utf-8 -*-
"""ORM 模型统一出口。

Alembic 的 target_metadata 依赖本模块把全部模型注册进 Base.metadata，
新增模型后务必在此处补一行导入，否则 autogenerate 会漏表。
"""
from app.models.biz import (
    BizClauseRisk,
    BizComplianceReport,
    BizConsultRecord,
    BizDraftDoc,
    BizReviewEvidence,
    BizReviewReport,
    BizReviewTask,
)
from app.models.kb import KbArticle, KbDocument, KbLaw, KbRetrievalLog
from app.models.sys import ROLE_ADMIN, ROLE_ENTERPRISE, ROLE_INDIVIDUAL, SysLlmTrace, SysOperationLog, SysRole, SysUser, SysUserRole

__all__ = [
    "BizClauseRisk",
    "BizComplianceReport",
    "BizConsultRecord",
    "BizDraftDoc",
    "BizReviewEvidence",
    "BizReviewReport",
    "BizReviewTask",
    "KbArticle",
    "KbDocument",
    "KbLaw",
    "KbRetrievalLog",
    "SysLlmTrace",
    "SysOperationLog",
    "SysRole",
    "SysUser",
    "SysUserRole",
    "ROLE_ADMIN",
    "ROLE_ENTERPRISE",
    "ROLE_INDIVIDUAL",
]
