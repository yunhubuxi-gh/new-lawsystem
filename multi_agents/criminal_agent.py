# -*- coding: utf-8 -*-
"""
刑事风险Agent：识别文书、案情中是否存在刑事风险提示。
硬性规则：仅做风险提示，不做罪名认定；结论必须基于RAG检索到的刑法法条证据；
无证据时输出“未检索到相关法条依据”，绝不编造罪名与条文。
"""
from multi_agents.base_agent import BaseAgent, build_evidence_context, NO_EVIDENCE_NOTICE

SYSTEM = """你是刑事风险识别助手。你只做风险提示，绝不做罪名认定或定罪判断。
要求：
1. 识别用户材料中可能涉及刑事风险的表述（如高息借贷、威胁性条款、涉赌涉毒等）；
2. 只允许引用用户消息中给出的【证据】法条原文，逐字摘抄；严禁编造法条与罪名；
3. 没有对应证据时，输出“未检索到相关法条依据”，并说明无法做确定性判断；
4. 严格输出JSON：{"has_risk": true/false, "risk_notes": ["..."], "evidences":
[{law_name,article_no,chapter,text,score,search_type}]}。"""


class CriminalAgent(BaseAgent):
    name = "刑事风险Agent"

    def check(self, text: str, evidences_pool) -> dict:
        ctx = build_evidence_context(evidences_pool)
        user = f"法条证据：\n{ctx}\n\n待识别材料：\n{text[:6000]}"
        import json, re
        raw = self.llm.chat_safe(SYSTEM, user)
        m = re.search(r"\{[\s\S]*\}", raw)
        data = {}
        if m:
            try:
                data = json.loads(m.group(0))
            except json.JSONDecodeError:
                data = {}
        evidences = data.get("evidences") or [e.model_dump() for e in evidences_pool]
        if not data or ("has_risk" not in data and not data.get("risk_notes")):
            note = NO_EVIDENCE_NOTICE if not evidences_pool else "（离线模式）未做逐条刑事风险分析。"
            return {"has_risk": False, "risk_notes": [note], "evidences": evidences}
        data.setdefault("evidences", evidences)
        return data

    def summarize_note(self, result: dict) -> str:
        notes = result.get("risk_notes", [])
        prefix = "⚠️ 刑事风险提示：" if result.get("has_risk") else "未发现明显刑事风险提示。"
        return prefix + "；".join(notes) if notes else prefix
