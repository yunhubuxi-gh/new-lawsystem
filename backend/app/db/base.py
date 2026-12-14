# -*- coding: utf-8 -*-
"""数据库基类与公共字段。"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, DateTime, Integer, func, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# 主键类型：MySQL 用 BIGINT，SQLite 必须退化为 INTEGER——
# SQLite 只有「INTEGER PRIMARY KEY」才会自增，BIGINT 会被当成普通列而不生成主键值。
BIGINT_PK = BigInteger().with_variant(Integer(), "sqlite")


class Base(DeclarativeBase):
    """全部 ORM 模型的基类。"""


class CreatedAtMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"), comment="创建时间"
    )


class TimestampMixin(CreatedAtMixin):
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=func.now(),
        comment="更新时间",
    )


class SoftDeleteMixin:
    """软删除标记。

    审查报告具有留痕价值：用户删除后管理员仍需可查，因此业务表不做物理 DELETE。
    """

    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True, comment="软删除时间")

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None
