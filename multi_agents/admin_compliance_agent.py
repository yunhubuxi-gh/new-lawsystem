# -*- coding: utf-8 -*-
"""
行政合规Agent：审查行政法律、监管合规，适配个人/企业合规体检场景（模式D）。
硬性规则：每条风险必须附带RAG检索到的法条证据；无证据时如实说明，禁止编造法条。
"""
from typing import List

from pydantic import BaseModel, Field

from multi_agents.base_agent import BaseAgent, build_evidence_context, NO_EVIDENCE_NOTICE
from multi_agents.schemas import ComplianceReport, ComplianceRiskItem

SYSTEM = """你是合规体检助手，服务对象：普通人、个体户、私企、央国企非法务岗位人员。
要求：
1. 根据用户描述的业务/生活场景，输出高频合规风险清单与整改建议（大白话）；
2. 个人版关注：银行卡出借、兼职陷阱、民间借贷、担保等风险；
   企业版关注：用工社保、税务发票、市场宣传、数据合规、安全生产、招投标合规等；
3. 每条风险必须基于用户消息中给出的【证据】法条原文，逐字摘抄引用；严禁编造法条与条号；
4. 没有对应证据时写明“未检索到相关法条依据”，不得输出确定性违法判断；
5. 严格输出JSON：{"risk_items":[{"risk_name","plain_explanation","severity":"高|中|低","suggestion",
"evidences":[{law_name,article_no,chapter,text,score,search_type}]}],"summary":"..."}。"""


class AdminComplianceAgent(BaseAgent):
    name = "行政合规Agent"

    def check(self, scenario_text: str, subject_type: str, evidences_pool) -> ComplianceReport:
        ctx = build_evidence_context(evidences_pool)
        user = (f"体检对象类型：{'个人' if subject_type == 'personal' else '企业'}\n"
                f"法条证据：\n{ctx}\n\n业务/生活场景描述：{scenario_text}")
        report = self.run_structured(SYSTEM, user, ComplianceReport)
        if not getattr(report, "risk_items", None):
            report = ComplianceReport(
                subject_type=subject_type,
                risk_items=[ComplianceRiskItem(
                    risk_name="通用提示",
                    plain_explanation=NO_EVIDENCE_NOTICE + "（离线模式未生成体检分析）",
                    severity="低", suggestion="请人工导入法律知识库后重新体检，或咨询执业律师")],
                summary=NO_EVIDENCE_NOTICE)
        return report
