# -*- coding: utf-8 -*-
"""
劳动法律Agent：劳动合同、劳务协议、竞业协议、工伤薪酬、劳动纠纷咨询。
覆盖模式B（劳动纠纷咨询：欠薪、违法辞退、工伤等）。
【注】模式A（合同审查）已迁移至 contract_review.py 专项流水线：
      RAG本地知识库 + DeepSeek外接API驱动，离线规则引擎已彻底移除。
硬性规则：每条结论必须附带RAG检索到的法条证据；无证据时如实说明，禁止编造。
"""
from multi_agents.base_agent import BaseAgent, build_evidence_context, NO_EVIDENCE_NOTICE
from multi_agents.schemas import (
    CaseConsultReport, EvidenceChecklistItem, ActionRouteStep,
)

SYSTEM_CONSULT = """你是面向普通劳动者的劳动纠纷咨询助手（欠薪、违法辞退、工伤、社保、竞业限制等）。
要求：
1. 大白话案情定性；
2. 证据清单：劳动合同、考勤记录、工资流水、工作沟通记录、工伤认定材料等；
3. 维权路线：协商→劳动监察投诉→劳动仲裁→诉讼，写清材料与渠道；
4. 只允许引用用户消息中给出的【证据】法条原文，严禁编造；无证据时写明“未检索到相关法条依据”；
5. 严格输出JSON，结构：{"case_summary_plain":"...","evidence_checklist":[{"item","why","how_to_get"}],
"action_route":[{"step":1,"name","materials":[],"channel","plain_guide",
"evidences":[{law_name,article_no,chapter,text,score,search_type}]}],
"public_resources":["劳动保障监察热线12333","12348热线","当地劳动人事争议仲裁委员会","法律援助中心"]}。"""


class LaborAgent(BaseAgent):
    name = "劳动法律Agent"

    def consult_case(self, case_text: str, evidences_pool) -> CaseConsultReport:
        ctx = build_evidence_context(evidences_pool)
        user = f"法条证据：\n{ctx}\n\n案情描述：{case_text}"
        report = self.run_structured(SYSTEM_CONSULT, user, CaseConsultReport)
        if not getattr(report, "action_route", None):
            report = CaseConsultReport(
                case_summary_plain=NO_EVIDENCE_NOTICE + "（离线模式未生成分析）",
                evidence_checklist=[EvidenceChecklistItem(
                    item="劳动合同、工资流水、考勤记录", why="证明劳动关系与欠薪事实",
                    how_to_get="向单位索取副本，银行打印流水，拍照保存")],
                action_route=[ActionRouteStep(step=1, name="劳动监察投诉", channel="当地劳动保障监察大队或12333",
                                              plain_guide="拖欠工资可直接投诉",
                                              evidences=list(evidences_pool))],
                public_resources=["12333劳动保障热线", "12348热线", "劳动人事争议仲裁委员会"])
        return report
