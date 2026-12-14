# -*- coding: utf-8 -*-
"""咨询 / 文书 / 合规体检的请求与响应模型（模式 B、C、D、E）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator


class ConsultAskIn(BaseModel):
    """案情咨询提问。question 同时作为 RouterAgent 的路由输入。"""

    question: str = Field(..., min_length=5, max_length=5000, description="用户问题，建议含时间、主体、争议焦点")
    session_id: Optional[str] = Field(None, max_length=36, description="会话标识，多轮追问时回传上一次的值")
    mode: str = Field("auto", description="auto=自动判断（B/E）；B=强制案情咨询；E=强制法条科普")

    @field_validator("mode")
    @classmethod
    def _check_mode(cls, v: str) -> str:
        v = (v or "auto").strip().upper()
        if v not in ("AUTO", "B", "E"):
            raise ValueError("mode 只能是 auto / B / E")
        return v


class DraftGenerateIn(BaseModel):
    """文书生成。facts 是案情要素，交给模式 C 生成初稿。"""

    doc_type: str = Field(..., max_length=50, description="起诉状/答辩状/劳动仲裁申请书/律师函/借条")
    facts: str = Field(..., min_length=10, max_length=8000, description="案情要素：当事人、时间、金额、诉求")
    title: Optional[str] = Field(None, max_length=255, description="自定义标题，留空由模型生成")

    @field_validator("doc_type")
    @classmethod
    def _check_doc_type(cls, v: str) -> str:
        v = (v or "").strip()
        allowed = ("起诉状", "答辩状", "劳动仲裁申请书", "律师函", "借条", "上诉状", "申请书")
        if v not in allowed:
            raise ValueError(f"doc_type 仅支持：{'/'.join(allowed)}")
        return v


class ComplianceCheckIn(BaseModel):
    """合规体检。answers 为问答清单，键值由前端表单决定，后端原样入库。"""

    subject_type: str = Field("personal", description="personal=个人 / enterprise=企业")
    industry: Optional[str] = Field(None, max_length=50)
    scale: Optional[str] = Field(None, max_length=50, description="规模：微型/小型/中型")
    answers: Dict[str, Any] = Field(default_factory=dict, description="体检问答，如 {'contract': '无书面合同'}")

    @field_validator("subject_type")
    @classmethod
    def _check_subject(cls, v: str) -> str:
        v = (v or "").strip().lower()
        if v not in ("personal", "enterprise"):
            raise ValueError("subject_type 只能是 personal / enterprise")
        return v


class ConsultOut(BaseModel):
    id: int
    session_id: Optional[str] = None
    question: str
    answer: Optional[Dict[str, Any]] = None
    domain: Optional[str] = None
    business_mode: Optional[str] = None
    guard_status: Optional[str] = None
    created_at: Optional[str] = None


class DraftOut(BaseModel):
    id: int
    doc_type: str
    title: Optional[str] = None
    body: Optional[str] = None
    status: str = "DRAFT"
    clause_notes: List[Dict[str, Any]] = Field(default_factory=list)
    fill_hints: List[str] = Field(default_factory=list)
    created_at: Optional[str] = None


class ComplianceOut(BaseModel):
    id: int
    subject_type: str
    industry: Optional[str] = None
    scale: Optional[str] = None
    score: Optional[int] = None
    summary: Optional[str] = None
    risk_items: List[Dict[str, Any]] = Field(default_factory=list)
    created_at: Optional[str] = None
