# -*- coding: utf-8 -*-
"""系统权限组 ORM 模型：sys_user / sys_role / sys_user_role / sys_operation_log。"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import BIGINT_PK, Base, CreatedAtMixin, SoftDeleteMixin, TimestampMixin

if TYPE_CHECKING:  # pragma: no cover
    from app.models.biz import BizReviewTask

ROLE_ADMIN = "ADMIN"
ROLE_ENTERPRISE = "ENTERPRISE"
ROLE_INDIVIDUAL = "INDIVIDUAL"


class SysUser(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "sys_user"
    __table_args__ = (
        UniqueConstraint("username", name="uk_user_username"),
        Index("idx_user_status", "status"),
        {"comment": "用户表"},
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True, comment="主键")
    username: Mapped[str] = mapped_column(String(50), nullable=False, comment="登录名")
    password_hash: Mapped[str] = mapped_column(String(100), nullable=False, comment="bcrypt 哈希")
    real_name: Mapped[Optional[str]] = mapped_column(String(50), comment="姓名")
    phone: Mapped[Optional[str]] = mapped_column(String(20), comment="手机号")
    email: Mapped[Optional[str]] = mapped_column(String(100), comment="邮箱")
    company_name: Mapped[Optional[str]] = mapped_column(String(100), comment="企业名称，仅企业用户填写")
    status: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"), comment="1 正常 / 0 禁用")
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime, comment="最后登录时间")

    roles: Mapped[List["SysRole"]] = relationship(
        secondary="sys_user_role", back_populates="users", lazy="selectin"
    )
    tasks: Mapped[List["BizReviewTask"]] = relationship(back_populates="user", lazy="select")

    @property
    def role_codes(self) -> List[str]:
        return [r.role_code for r in self.roles]

    @property
    def is_active(self) -> bool:
        return self.status == 1 and self.deleted_at is None


class SysRole(Base, CreatedAtMixin):
    __tablename__ = "sys_role"
    __table_args__ = (
        UniqueConstraint("role_code", name="uk_role_code"),
        {"comment": "角色表"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True, comment="主键")
    role_code: Mapped[str] = mapped_column(String(30), nullable=False, comment="ADMIN / ENTERPRISE / INDIVIDUAL")
    role_name: Mapped[str] = mapped_column(String(50), nullable=False, comment="角色名称")
    description: Mapped[Optional[str]] = mapped_column(String(200), comment="职责说明")

    users: Mapped[List["SysUser"]] = relationship(secondary="sys_user_role", back_populates="roles")


class SysUserRole(Base):
    __tablename__ = "sys_user_role"
    __table_args__ = (
        UniqueConstraint("user_id", "role_id", name="uk_user_role"),
        Index("idx_ur_role", "role_id"),
        {"comment": "用户角色关联表"},
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="CASCADE", name="fk_ur_user"), nullable=False, comment="用户 id"
    )
    role_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("sys_role.id", name="fk_ur_role"), nullable=False, comment="角色 id"
    )


class SysOperationLog(Base, CreatedAtMixin):
    __tablename__ = "sys_operation_log"
    __table_args__ = (
        Index("idx_log_user", "user_id"),
        Index("idx_log_time", "created_at"),
        Index("idx_log_op", "operation"),
        {"comment": "操作日志表"},
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    user_id: Mapped[Optional[int]] = mapped_column(BigInteger, comment="操作人，未登录为 NULL")
    operation: Mapped[str] = mapped_column(String(50), nullable=False, comment="LOGIN / REVIEW_SUBMIT / KB_INGEST / EXPORT")
    target_type: Mapped[Optional[str]] = mapped_column(String(30), comment="操作对象类型")
    target_id: Mapped[Optional[int]] = mapped_column(BigInteger, comment="操作对象主键")
    detail: Mapped[Optional[str]] = mapped_column(String(500), comment="操作摘要")
    ip: Mapped[Optional[str]] = mapped_column(String(50), comment="来源 IP")
    user_agent: Mapped[Optional[str]] = mapped_column(String(255), comment="客户端标识")


class SysLlmTrace(Base, CreatedAtMixin):
    """第 16 张扩展表：模型调用追踪，支撑成本核算与消融实验。"""

    __tablename__ = "sys_llm_trace"
    __table_args__ = (
        Index("idx_llm_trace", "trace_id"),
        Index("idx_llm_stage", "stage"),
        {"comment": "模型调用追踪表（扩展表）"},
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    trace_id: Mapped[Optional[str]] = mapped_column(String(36))
    task_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    stage: Mapped[Optional[str]] = mapped_column(String(50), comment="identify/retrieve/judge/report")
    model: Mapped[Optional[str]] = mapped_column(String(50))
    prompt_tokens: Mapped[Optional[int]] = mapped_column(Integer)
    output_tokens: Mapped[Optional[int]] = mapped_column(Integer)
    elapsed_ms: Mapped[Optional[int]] = mapped_column(Integer)
    success: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    error_msg: Mapped[Optional[str]] = mapped_column(String(500))
