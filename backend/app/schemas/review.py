# -*- coding: utf-8 -*-
"""合同审查相关 Pydantic 模型。"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

OurRole = Literal["甲方", "乙方"]


class ReviewSubmitForm(BaseModel):
    """提交审查的文本参数（文件走 multipart，不在此模型内）。"""

    text: str = Field("", description="直接粘贴的合同正文，与文件二选一")
    doc_name: str = Field("", max_length=255, description="合同名称（粘贴文本时用于报告标题）")
    our_role: OurRole = Field("甲方", description="我方立场，影响风险判定方向")
    focus: str = Field("", max_length=200, description="重点关注点，逗号分隔")
    doc_type: str = Field("", max_length=50, description="合同类型，留空则由系统识别")


class ClauseRiskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: Optional[int] = None
    clause_id: Optional[str] = None
    clause_text: Optional[str] = None
    risk_level: Optional[str] = None
    risk_type: Optional[str] = None
    stance: Optional[str] = None
    quoted_span: Optional[str] = None
    position: Optional[str] = None
    risk_interpretation: Optional[str] = None
    suggestion: Optional[str] = None
    plain_explanation: Optional[str] = None
    evidences: List[Dict[str, Any]] = Field(default_factory=list, description="该条款引用的法条证据")


class TaskSubmitOut(BaseModel):
    task_id: int
    task_no: str
    status: str
    message: str = "任务已提交，请轮询进度"


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    task_no: str
    doc_name: str
    doc_type: Optional[str] = None
    our_role: Optional[str] = None
    status: str
    progress: int = 0
    stage: Optional[str] = None
    error_msg: Optional[str] = None
    elapsed_ms: Optional[int] = None
    created_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class TaskListItem(TaskOut):
    risk_high: int = 0
    risk_medium: int = 0
    risk_low: int = 0
    fairness_grade: Optional[str] = None
    overall_summary: Optional[str] = None


class TaskProgressOut(BaseModel):
    task_id: int
    status: str
    progress: int
    stage: Optional[str] = None
    error_msg: Optional[str] = None
    elapsed_ms: Optional[int] = None


class ReportOut(BaseModel):
    task: TaskOut
    clause_count: int = 0
    risk_high: int = 0
    risk_medium: int = 0
    risk_low: int = 0
    fairness_grade: Optional[str] = None
    fairness_rationale: Optional[str] = None
    overall_summary: Optional[str] = None
    guard_status: Optional[str] = None
    guard_retry_count: int = 0
    guard_message: Optional[str] = None
    warnings: List[str] = Field(default_factory=list)
    disclaimer: str = ""
    clauses: List[ClauseRiskOut] = Field(default_factory=list)
    report: Optional[Dict[str, Any]] = Field(None, description="完整报告快照（report_json）")


class RecheckRequest(BaseModel):
    fragment: str = Field(..., min_length=1, description="需要重审的合同片段原文")
    our_role: OurRole = "甲方"
    focus: str = ""


class BatchSubmitOut(BaseModel):
    submitted: int = 0
    failed: int = 0
    tasks: List[TaskSubmitOut] = Field(default_factory=list)
    errors: List[Dict[str, str]] = Field(default_factory=list)
