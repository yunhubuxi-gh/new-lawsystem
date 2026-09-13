# -*- coding: utf-8 -*-
"""
民商事法律Agent：民法典、合同、买卖、租赁、合作、民间借贷等。
覆盖模式B（民商事案情咨询）。
【注】模式A（合同审查）已迁移至 contract_review.py 专项流水线：
      RAG本地知识库 + DeepSeek外接API驱动，离线规则引擎已彻底移除。
硬性规则：每条咨询结论必须附带RAG检索到的法条证据；无证据时如实说明。
"""
from multi_agents.base_agent import BaseAgent, build_evidence_context, NO_EVIDENCE_NOTICE
from multi_agents.schemas import (
    CaseConsultReport, EvidenceChecklistItem, ActionRouteStep,
)

SYSTEM_CONSULT = """你是面向普通人的民商事案情咨询助手（民间借贷、买卖、租赁、押金等纠纷）。
要求：
1. 用大白话给案情定性；输出证据收集清单（明确说要保存哪些聊天记录、转账记录、录音、单据）；
2. 输出完整分步维权路线：协商→调解→投诉/仲裁→诉讼，每步写清需要什么材料、去哪里办；
3. 只允许引用用户消息中给出的【证据】法条原文，逐字摘抄；严禁编造法条；
4. 没有对应证据时写明“未检索到相关法条依据”；
5. 严格输出JSON，结构：{"case_summary_plain":"...","evidence_checklist":[{"item","why","how_to_get"}],
"action_route":[{"step":1,"name","materials":[],"channel","plain_guide",
"evidences":[{law_name,article_no,chapter,text,score,search_type}]}],
"public_resources":["法律援助中心","12348热线","人民调解委员会"]}。"""


class CivilAgent(BaseAgent):
    name = "民商事法律Agent"

    # ---------- 模式B：民商事案情咨询 ----------
    def consult_case(self, case_text: str, evidences_pool) -> CaseConsultReport:
        ctx = build_evidence_context(evidences_pool)
        user = f"法条证据：\n{ctx}\n\n案情描述：{case_text}"
        report = self.run_structured(SYSTEM_CONSULT, user, CaseConsultReport)
        if not getattr(report, "action_route", None):
            report = CaseConsultReport(
                case_summary_plain=NO_EVIDENCE_NOTICE + "（当前未生成分析，建议配置LLM后重试）",
                evidence_checklist=[EvidenceChecklistItem(
                    item="相关聊天记录与转账凭证", why="证明事实经过",
                    how_to_get="截图并保留原始载体")],
                action_route=[ActionRouteStep(
                    step=1, name="协商", channel="与对方直接沟通",
                    plain_guide="先友好协商解决",
                    evidences=list(evidences_pool))],
                public_resources=["12348公共法律服务热线", "当地法律援助中心", "人民调解委员会"],
            )
        return report
