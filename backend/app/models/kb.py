# -*- coding: utf-8 -*-
"""知识库组 ORM 模型：kb_law / kb_article / kb_document / kb_retrieval_log。"""
from __future__ import annotations

from datetime import date, datetime
from typing import List, Optional

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import BIGINT_PK, Base, CreatedAtMixin, SoftDeleteMixin

STATUS_VALID = "现行有效"
STATUS_REVISED = "已修订"
STATUS_REPEALED = "已废止"


class KbLaw(Base, CreatedAtMixin, SoftDeleteMixin):
    __tablename__ = "kb_law"
    __table_args__ = (
        UniqueConstraint("law_name", name="uk_law_name"),
        Index("idx_law_status", "status"),
        Index("idx_law_domain", "domain"),
        {"comment": "法律表"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    law_name: Mapped[str] = mapped_column(String(100), nullable=False, comment="法律全称")
    short_name: Mapped[Optional[str]] = mapped_column(String(50), comment="简称")
    law_level: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'法律'"), comment="法律/行政法规/司法解释/部门规章"
    )
    domain: Mapped[Optional[str]] = mapped_column(String(30), comment="民事/劳动/刑事/行政/金融/知识产权")
    promulgate_org: Mapped[Optional[str]] = mapped_column(String(100), comment="制定机关")
    effective_date: Mapped[Optional[date]] = mapped_column(Date, comment="施行日期")
    revision_date: Mapped[Optional[date]] = mapped_column(Date, comment="最近修订日期")
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'现行有效'"), comment="现行有效/已修订/已废止"
    )
    article_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), comment="法条总数")

    articles: Mapped[List["KbArticle"]] = relationship(
        back_populates="law", cascade="all, delete-orphan", passive_deletes=True
    )
    documents: Mapped[List["KbDocument"]] = relationship(back_populates="law")


class KbArticle(Base, CreatedAtMixin):
    __tablename__ = "kb_article"
    __table_args__ = (
        UniqueConstraint("law_id", "article_no", name="uk_article_law_no"),
        Index("idx_article_index", "law_id", "article_index"),
        Index("idx_article_status", "status"),
        {"comment": "法条表"},
    )

    id: Mapped[int] = mapped_column(
        BIGINT_PK, primary_key=True, autoincrement=True, comment="主键，与向量库 metadata.article_id 对应"
    )
    law_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("kb_law.id", name="fk_article_law"), nullable=False, comment="所属法律"
    )
    article_no: Mapped[str] = mapped_column(String(20), nullable=False, comment="条号，如 第四百九十六条")
    article_index: Mapped[Optional[int]] = mapped_column(Integer, comment="条号数字化，如 496")
    chapter: Mapped[Optional[str]] = mapped_column(String(100), comment="所属编章节")
    content: Mapped[str] = mapped_column(Text, nullable=False, comment="法条正文")
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), comment="正文字数")
    keywords: Mapped[Optional[str]] = mapped_column(String(255), comment="关键词，辅助 BM25")
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'现行有效'"), comment="冗余法律状态，供向量库过滤"
    )
    superseded_by: Mapped[Optional[int]] = mapped_column(BigInteger, comment="被哪条替代")

    law: Mapped["KbLaw"] = relationship(back_populates="articles")


class KbDocument(Base, CreatedAtMixin, SoftDeleteMixin):
    __tablename__ = "kb_document"
    __table_args__ = (
        UniqueConstraint("file_hash", name="uk_doc_hash"),
        Index("idx_doc_law", "law_id"),
        {"comment": "入库文档表"},
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    law_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("kb_law.id", name="fk_doc_law"), nullable=False, comment="关联法律"
    )
    file_name: Mapped[str] = mapped_column(String(255), nullable=False, comment="原始文件名")
    file_path: Mapped[str] = mapped_column(String(500), nullable=False, comment="存储路径")
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False, comment="SHA-256，防重复入库")
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), comment="切分后的法条数")
    ingest_status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'PENDING'"), comment="PENDING/PROCESSING/SUCCESS/FAILED"
    )
    error_msg: Mapped[Optional[str]] = mapped_column(String(500))
    uploaded_by: Mapped[Optional[int]] = mapped_column(BigInteger, comment="上传管理员")

    law: Mapped["KbLaw"] = relationship(back_populates="documents")


class KbRetrievalLog(Base, CreatedAtMixin):
    __tablename__ = "kb_retrieval_log"
    __table_args__ = (
        Index("idx_ret_trace", "trace_id"),
        Index("idx_ret_time", "created_at"),
        {"comment": "检索日志表"},
    )

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    trace_id: Mapped[Optional[str]] = mapped_column(String(36))
    task_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    query_text: Mapped[Optional[str]] = mapped_column(String(500), comment="原始查询")
    rewritten_query: Mapped[Optional[str]] = mapped_column(String(500), comment="改写后查询")
    bm25_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), comment="BM25 召回条数")
    vector_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), comment="向量召回条数")
    fused_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), comment="融合后条数")
    reranked_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), comment="重排后条数")
    top_ids: Mapped[Optional[str]] = mapped_column(String(500), comment="最终入选法条 id")
    elapsed_ms: Mapped[Optional[int]] = mapped_column(Integer)
