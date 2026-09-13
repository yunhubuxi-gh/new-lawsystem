# -*- coding: utf-8 -*-
"""
Agent 基类：统一封装 RAG 检索 + LLM 调用 + JSON 结构化解析。
硬性规则：
- Agent产出任何法律结论前必须先调 RAG，检索证据随输出一起留存；
- 知识库为空/未命中时，explanation 写明“未检索到相关法条依据”，不输出确定性法律判断。
"""
import json
import re
from typing import List, Type

from pydantic import BaseModel, ValidationError

import config
from legal_rag.retriever import get_rag
from legal_rag.schemas import RetrievedEvidence
from llm_client import get_llm

NO_EVIDENCE_NOTICE = "未检索到相关法条依据，以下仅为一般性信息，不构成确定性法律判断。"


def build_evidence_context(evidences: List[RetrievedEvidence]) -> str:
    """把检索证据拼成给LLM的法条上下文（严禁编造：只能引用这些原文）"""
    if not evidences:
        return "【注意】未检索到任何法条证据。你不得引用、编造任何法律条文；"
    lines = []
    for i, e in enumerate(evidences, 1):
        lines.append(f"[证据{i}] {e.law_name} {e.article_no}：{e.text}")
    return "\n".join(lines) + "\n【规则】你只能基于以上证据原文给出结论；引用时逐字摘抄证据中的法条，禁止编造条号或条文。"


def extract_json(text: str):
    """从LLM输出中提取JSON（容忍 ```json 包裹与首尾杂文本）"""
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


class BaseAgent:
    """全部业务Agent的基类"""
    name: str = "BaseAgent"

    def __init__(self):
        self.rag = get_rag()
        self.llm = get_llm()

    def retrieve(self, query: str, top_k: int = None):
        return self.rag.search(query, top_k)

    def run_structured(self, system: str, user: str, model_cls: Type[BaseModel]) -> BaseModel:
        """调LLM并解析为 Pydantic 模型；解析失败时重试一次后降级填充。"""
        from multi_agents import performance as perf_mod
        for attempt in range(2):
            with perf_mod.llm_purpose(f"大模型·业务Agent生成（{self.name}）"):
                raw = self.llm.chat_safe(system, user)
            data = extract_json(raw)
            if data is not None:
                try:
                    return model_cls.model_validate(data)
                except ValidationError as e:
                    user = user + f"\n\n上一次输出不符合JSON结构要求（{e.errors()[0]}），请严格按字段定义重新输出。"
        # 降级：返回空骨架（含无证据提示），由Guard兜底说明
        fallback = model_cls.model_construct()
        return fallback

    # 硬性规则第2条：无证据时必须附加说明
    @staticmethod
    def no_evidence_notice(evidences) -> str:
        return "" if evidences else NO_EVIDENCE_NOTICE
