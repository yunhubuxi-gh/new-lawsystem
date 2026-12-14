# -*- coding: utf-8 -*-
"""业务组 ORM 模型：# 审查任务 / 报告 / 条款风险 / 法条引用 / 咨询 / 文书 / 合规体检。"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import List, Optional

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import BIGINT_PK, Base, CreatedAtMixin, SoftDeleteMixin, TimestampMixin

LONGTEXT_TYPE = LONGTEXT().with_variant(Text(), "sqlite")

TASK_PENDING = "PENDING"
TASK_RUNNING = "RUNNING"
TASK_SUCCESS = "SUCCESS"
TASK_FAILED = "FAILED"
TASK_CANCELLED = "CANCELLED"


class BizReviewTask(Base, CreatedAtMixin, SoftDeleteMixin):
    __tablename__ = "biz_review_task"
    __table_args__ = (
        UniqueConstraint("task_no", name="uk_task_no"),
        Index("idx_task_user_time", "user_id", "created_at"),
        Index("idx_task_status", "status"),
        Index("idx_task_hash", "file_hash"),
        {"comment": "审查任务表"},
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True, comment="主键，即 task_id")
    task_no: Mapped[str] = mapped_column(String(32), nullable=False, comment="业务编号 RV20261116001")
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", name="fk_task_user"), nullable=False, comment="提交人"
    )
    doc_name: Mapped[str] = mapped_column(String(255), nullable=False, comment="原始文件名")
    doc_type: Mapped[Optional[str]] = mapped_column(String(50), comment="合同类型")
    our_role: Mapped[Optional[str]] = mapped_column(String(10), comment="甲方/乙方")
    file_path: Mapped[Optional[str]] = mapped_column(String(500), comment="原件路径")
    file_hash: Mapped[Optional[str]] = mapped_column(String(64), comment="SHA-256，命中缓存与去重")
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'PENDING'"), comment="PENDING/RUNNING/SUCCESS/FAILED"
    )
    progress: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), comment="0-100")
    stage: Mapped[Optional[str]] = mapped_column(String(50), comment="当前阶段描述")
    error_msg: Mapped[Optional[str]] = mapped_column(String(500), comment="失败原因")
    elapsed_ms: Mapped[Optional[int]] = mapped_column(Integer, comment="总耗时毫秒")
    trace_id: Mapped[Optional[str]] = mapped_column(String(36), comment="全链路追踪标识")
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, comment="完成时间")

    user: Mapped["object"] = relationship("SysUser", back_populates="tasks", lazy="joined")  # type: ignore[name-defined]
    report: Mapped[Optional["BizReviewReport"]] = relationship(
        back_populates="task", uselist=False, cascade="all, delete-orphan"
    )


class BizReviewReport(Base, CreatedAtMixin, SoftDeleteMixin):
    __tablename__ = "biz_review_report"
    __table_args__ = (
        UniqueConstraint("task_id", name="uk_report_task"),
        Index("idx_report_grade", "fairness_grade"),
        {"comment": "审查报告表"},
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("biz_review_task.id", name="fk_report_task"), nullable=False, comment="关联任务，一对一"
    )
    clause_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), comment="条款总数")
    risk_high: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), comment="高风险数")
    risk_medium: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), comment="中风险数")
    risk_low: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), comment="低风险数")
    fairness_grade: Mapped[Optional[str]] = mapped_column(String(1), comment="公平性等级 A/B/C/D")
    overall_summary: Mapped[Optional[str]] = mapped_column(Text, comment="总体结论")
    report_json: Mapped[Optional[dict]] = mapped_column(JSON, comment="完整报告快照，保证历史可复现")
    guard_status: Mapped[Optional[str]] = mapped_column(
        String(20), comment="PASSED/REJECTED_RETRIED/DEGRADED"
    )
    guard_retry_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0"), comment="驳回重试次数"
    )

    task: Mapped["BizReviewTask"] = relationship(back_populates="report")
    clause_risks: Mapped[List["BizClauseRisk"]] = relationship(
        back_populates="report", cascade="all, delete-orphan", passive_deletes=True
    )


class BizClauseRisk(Base, CreatedAtMixin):
    __tablename__ = "biz_clause_risk"
    __table_args__ = (
        Index("idx_clause_report", "report_id"),
        Index("idx_clause_level", "risk_level"),
        Index("idx_clause_type", "risk_type"),
        {"comment": "条款风险明细表"},
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    report_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("biz_review_report.id", ondelete="CASCADE", name="fk_clause_report"),
        nullable=False,
        comment="关联报告",
    )
    clause_id: Mapped[Optional[str]] = mapped_column(String(20), comment="条款编号 4.2")
    clause_text: Mapped[Optional[str]] = mapped_column(Text, comment="条款原文")
    risk_level: Mapped[Optional[str]] = mapped_column(String(10), comment="高/中/低/无风险")
    risk_type: Mapped[Optional[str]] = mapped_column(String(50), comment="无效条款/不公平格式条款/需要留意")
    stance: Mapped[Optional[str]] = mapped_column(String(10), comment="favorable/neutral/caution")
    quoted_span: Mapped[Optional[str]] = mapped_column(Text, comment="风险所在原文片段")
    position: Mapped[Optional[str]] = mapped_column(String(100), comment="原文位置描述")
    risk_interpretation: Mapped[Optional[str]] = mapped_column(Text, comment="风险解读")
    suggestion: Mapped[Optional[str]] = mapped_column(Text, comment="修改建议")
    plain_explanation: Mapped[Optional[str]] = mapped_column(Text, comment="通俗解释")

    report: Mapped["BizReviewReport"] = relationship(back_populates="clause_risks")


class BizReviewEvidence(Base):
    __tablename__ = "biz_review_evidence"
    __table_args__ = (
        Index("idx_ev_report", "report_id"),
        Index("idx_ev_clause", "clause_risk_id"),
        Index("idx_ev_article", "article_id"),
        {"comment": "报告法条引用关联表"},
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    report_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("biz_review_report.id", ondelete="CASCADE", name="fk_ev_report"),
        nullable=False,
        comment="关联报告",
    )
    clause_risk_id: Mapped[Optional[int]] = mapped_column(BigInteger, comment="关联条款风险，NULL 表示报告级引用")
    article_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("kb_article.id", name="fk_ev_article"), nullable=False, comment="关联法条"
    )
    relevance_score: Mapped[Optional[Decimal]] = mapped_column(
        Numeric(8, 4), comment="重排相关性得分（logit 可大于 10，故不能沿用 DECIMAL(5,4)）"
    )
    cited_in_text: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0"), comment="是否在正文被实际引用"
    )


class BizConsultRecord(Base, CreatedAtMixin, SoftDeleteMixin):
    __tablename__ = "biz_consult_record"
    __table_args__ = (
        Index("idx_consult_user_time", "user_id", "created_at"),
        Index("idx_consult_session", "session_id"),
        {"comment": "咨询记录表"},
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    session_id: Mapped[Optional[str]] = mapped_column(String(36), comment="会话标识，支持多轮追问")
    question: Mapped[str] = mapped_column(Text, nullable=False, comment="用户问题")
    answer_json: Mapped[Optional[dict]] = mapped_column(JSON, comment="结构化答复")
    domain: Mapped[Optional[str]] = mapped_column(String(30), comment="路由到的领域")


class BizDraftDoc(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "biz_draft_doc"
    __table_args__ = (
        Index("idx_draft_user", "user_id"),
        Index("idx_draft_type", "doc_type"),
        {"comment": "文书草稿表"},
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    doc_type: Mapped[str] = mapped_column(String(50), nullable=False, comment="起诉状/答辩状/劳动仲裁申请书/律师函")
    title: Mapped[Optional[str]] = mapped_column(String(255))
    body: Mapped[Optional[str]] = mapped_column(LONGTEXT_TYPE, comment="正文")
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'DRAFT'"), comment="DRAFT/FINAL")
    exported_path: Mapped[Optional[str]] = mapped_column(String(500), comment="最近导出路径")


class BizComplianceReport(Base, CreatedAtMixin, SoftDeleteMixin):
    __tablename__ = "biz_compliance_report"
    __table_args__ = (
        Index("idx_comp_user", "user_id"),
        {"comment": "合规体检表"},
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    subject_type: Mapped[str] = mapped_column(String(20), nullable=False, comment="个人/企业")
    industry: Mapped[Optional[str]] = mapped_column(String(50), comment="行业")
    scale: Mapped[Optional[str]] = mapped_column(String(50), comment="规模")
    checklist_json: Mapped[Optional[dict]] = mapped_column(JSON, comment="体检项与结论")
    score: Mapped[Optional[int]] = mapped_column(Integer, comment="合规得分")
