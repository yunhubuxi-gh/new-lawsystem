# -*- coding: utf-8 -*-
"""知识库模块请求/响应模型。"""
from __future__ import annotations

from datetime import date
from typing import Optional

from pydantic import BaseModel, Field, field_validator

from app.models.kb import STATUS_VALID

# 与库中 kb_law.domain 实际取值保持一致（民事/劳动/刑事/行政/金融/知识产权）
ALLOWED_DOMAINS = ("民事", "劳动", "刑事", "行政", "金融", "知识产权")
ALLOWED_LEVELS = ("法律", "行政法规", "司法解释", "部门规章", "地方性法规")
ALLOWED_STATUS = ("现行有效", "已修订", "已废止")


class LawImportIn(BaseModel):
    """导入一部法律：正文直传（前端读取 txt 后提交），服务端负责按条切片。"""

    law_name: str = Field(..., min_length=2, max_length=100, description="法律全称，如 中华人民共和国劳动合同法")
    content: str = Field(..., min_length=10, description="法律正文，需含「第X条」条号")
    domain: str = Field("民事", description="民事/劳动/刑事/行政/金融/知识产权")
    law_level: str = Field("法律", description="法律/行政法规/司法解释/部门规章")
    short_name: Optional[str] = Field(None, max_length=50, description="简称")
    status: str = Field(STATUS_VALID, description="现行有效/已修订/已废止")
    effective_date: Optional[date] = None
    revision_date: Optional[date] = None
    promulgate_org: Optional[str] = Field(None, max_length=100)
    overwrite: bool = Field(False, description="同名法律已存在时是否覆盖重建（旧法条将被删除）")

    @field_validator("law_name", "content")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @field_validator("law_name")
    @classmethod
    def _no_brackets(cls, v: str) -> str:
        """统一去掉书名号，避免「《X法》」与「X法」被当成两部法律。"""
        return v.strip().strip("《》").strip()

    @field_validator("domain")
    @classmethod
    def _check_domain(cls, v: str) -> str:
        if v not in ALLOWED_DOMAINS:
            raise ValueError(f"domain 只能是 {'/'.join(ALLOWED_DOMAINS)}")
        return v

    @field_validator("law_level")
    @classmethod
    def _check_level(cls, v: str) -> str:
        if v not in ALLOWED_LEVELS:
            raise ValueError(f"law_level 只能是 {'/'.join(ALLOWED_LEVELS)}")
        return v

    @field_validator("status")
    @classmethod
    def _check_status(cls, v: str) -> str:
        if v not in ALLOWED_STATUS:
            raise ValueError(f"status 只能是 {'/'.join(ALLOWED_STATUS)}")
        return v


class ReindexIn(BaseModel):
    """重建索引参数。"""

    persist: bool = Field(True, description="是否把向量缓存落盘，便于下次启动直接复用")
