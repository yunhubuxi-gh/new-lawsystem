# -*- coding: utf-8 -*-
"""
全部Agent输出强制使用 Pydantic 结构化模型。
硬性规则：任何建议/风险结论都必须携带 evidences（RAG检索法条证据）；
没有证据时 explanation 必须写明“未检索到相关法条依据”，禁止输出确定性法律判断。
"""
from typing import List, Optional, Literal
from pydantic import BaseModel, Field

from legal_rag.schemas import RetrievedEvidence

Stance = Literal["favorable", "neutral", "adverse"]  # 对我方有利/中性/对对方有利（需警惕）


class EvidenceBacked(BaseModel):
    """所有结论项的基类：附带法条证据"""
    evidences: List[RetrievedEvidence] = Field(default_factory=list)


# ---------- 模式A：合同/文书审查 ----------
# 风险等级三档 + 无风险（用户硬性业务规则：高/中/低三选一标记）
RiskLevel = Literal["高风险", "中风险", "低风险", "无风险"]


class RiskSummary(BaseModel):
    total: int = 0
    high: int = 0
    medium: int = 0
    low: int = 0
    no_evidence_notice: str = ""  # 检索为空时的明确提示


class ClauseRisk(EvidenceBacked):
    clause_id: str
    clause_text: str
    risk_level: RiskLevel = "无风险"
    risk_type: str = ""  # 无效条款/不公平格式条款/需要留意
    quoted_span: str = ""  # 【合同原文片段】风险所在的原文
    risk_interpretation: str = ""  # 【风险解读】
    suggestion: str = ""  # 【修改建议】
    position: str = ""  # 【原文位置】该片段在原合同中的大致位置（程序定位，如"第四条 · 原文约第512字"）
    # —— 兼容字段：旧前端与评测脚本仍在用，不删 ——
    stance: Stance = "neutral"
    plain_explanation: str = ""
    risk_points: List[str] = Field(default_factory=list, description="对我方的风险点（通俗表达）")


# 旧别名：避免其它模块 import 失败
ClauseReview = ClauseRisk


class FairnessScore(BaseModel):
    grade: Literal["A", "B", "C", "D"]  # 由 A-F 收紧为四档（D=大量无效霸王条款，风险最高）
    rationale: str


class ContractReviewReport(BaseModel):
    business_mode: Literal["A"] = "A"
    doc_name: str
    our_role: str = Field(..., description="甲方/乙方")
    doc_type: str = Field("", description="前置识别的合同类型（辅助信息，仅用于优化检索，不构成结论）")
    clauses: List[ClauseRisk] = Field(default_factory=list)
    risk_summary: RiskSummary = RiskSummary()
    fairness: Optional[FairnessScore] = None
    overall_summary: str = ""
    criminal_risk_note: str = ""


# ---------- 模式B：案情咨询+维权路线 ----------
class EvidenceChecklistItem(BaseModel):
    item: str = Field(..., description="证据名称，如：微信聊天记录")
    why: str = Field(..., description="为什么需要它（大白话）")
    how_to_get: str = Field(..., description="如何取得/保存")


class ActionRouteStep(EvidenceBacked):
    step: int
    name: str = Field(..., description="协商/调解/投诉/仲裁/诉讼")
    materials: List[str] = Field(default_factory=list)
    channel: str = Field(..., description="办理渠道（如：当地劳动监察大队）")
    plain_guide: str = ""


class CaseConsultReport(BaseModel):
    business_mode: Literal["B"] = "B"
    case_summary_plain: str = Field(..., description="通俗案情定性")
    evidence_checklist: List[EvidenceChecklistItem] = Field(default_factory=list)
    action_route: List[ActionRouteStep] = Field(default_factory=list)
    public_resources: List[str] = Field(default_factory=list, description="法律援助/12348等")
    criminal_risk_note: str = ""
    precedent_hint: str = Field(default="", description="判例检索接口预留提示")


# ---------- 模式C：文书初稿生成 ----------
class DraftClauseNote(EvidenceBacked):
    clause_text: str
    note: str = Field(..., description="该条款对应的法条说明（大白话）")


class DocumentDraft(BaseModel):
    business_mode: Literal["C"] = "C"
    doc_type: str
    title: str
    body: str = Field(..., description="符合司法格式的文书正文")
    clause_notes: List[DraftClauseNote] = Field(default_factory=list)
    fill_hints: List[str] = Field(default_factory=list, description="需用户补充的要素提示")


# ---------- 模式D：合规体检 ----------
class ComplianceRiskItem(EvidenceBacked):
    risk_name: str
    plain_explanation: str
    severity: Literal["高", "中", "低"] = "中"
    suggestion: str = ""


class ComplianceReport(BaseModel):
    business_mode: Literal["D"] = "D"
    subject_type: Literal["personal", "enterprise"] = "personal"
    risk_items: List[ComplianceRiskItem] = Field(default_factory=list)
    summary: str = ""


# ---------- 模式E：法条通俗科普 ----------
class QAResponse(BaseModel):
    business_mode: Literal["E"] = "E"
    question: str
    plain_answer: str = Field(..., description="大白话解释")
    risk_tips: List[str] = Field(default_factory=list)
    practical_tips: List[str] = Field(default_factory=list)
    evidences: List[RetrievedEvidence] = Field(default_factory=list)


# ---------- Guard 校验结果 ----------
class GuardRejectedItem(BaseModel):
    location: str
    content: str
    reason: str


class GuardCheckResult(BaseModel):
    passed: bool
    rejected_items: List[GuardRejectedItem] = Field(default_factory=list)
    retried_count: int = 0
    message: str = ""
    warnings: List[str] = Field(default_factory=list, description="覆盖度警告等非拦截类提示（前端展示）")


# ---------- Router 汇总输出 ----------
class FinalOutput(BaseModel):
    business_mode: str
    data: dict = Field(..., description="对应业务模式的结构化报告")
    guard: GuardCheckResult
    disclaimer: str
    # 【性能埋点】全链路耗时诊断（可选，不传不影响原有结构；含每步耗时/瓶颈/生成的优化方案）
    perf: Optional[dict] = Field(None, description="全链路耗时诊断：各环节耗时、瓶颈识别、动态生成的优化方案")
