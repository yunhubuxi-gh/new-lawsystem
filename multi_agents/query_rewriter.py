# -*- coding: utf-8 -*-
"""
Query 改写模块（合同审查检索质量优化）
================================================================
⛔ 永久安全禁令（全项目强制生效）：禁止任何爬虫/联网抓取政府官网法条；
   全部法律素材只能来源于本地向量知识库。

功能：拿到待审查的合同片段，用 LLM 提取法律关键信息（合同性质、标的、双方义务、
金额/期限、违约情形、争议解决方式等），生成 2-3 条扩展法条检索 query；
原始 query + 改写 query 一起送入混合检索（由 ContractReviewPipeline.retrieve_law_set 调用）。

设计约束：
- 开关 config.QUERY_REWRITE_ENABLED：关闭时本模块完全不参与，检索链路复用旧逻辑，零额外LLM调用；
- LLM 调用失败/输出不可解析 → 降级为"合同关键词组合"兜底改写，绝不让检索失败；
- 原始 query 与改写 query 均记录到调试日志（data/contract_review.log），便于排查检索不到的问题。
"""
import json
import re
from typing import List, Tuple

import config

REWRITE_SYSTEM = """你是法律检索query生成器。阅读给到的合同文本，提取法律关键信息
（合同性质、标的、双方主要权利义务、金额/期限、违约情形、担保、争议解决方式等），
生成面向法条检索的中文query，帮助从法律知识库召回相关法条。
要求：每条query包含 法律名称关键词（如"民法典"）+ 具体法律概念（如"押金返还""违约金过高"）；
只输出JSON数组（字符串数组，最多3条），不要任何其他文字。示例：["民法典 租赁合同 押金返还","民法典 违约金过高 调整"]"""

# 关键词兜底：合同正文高频法律词 → query 组合（LLM不可用时的确定性降级）
_KEYWORD_DOMAINS = [
    (["押金", "定金", "保证金"], "押金返还"),
    (["违约金", "滞纳金", "赔偿金"], "违约金过高"),
    (["维修", "修缮"], "维修义务"),
    (["转租", "分租"], "转租"),
    (["续租", "续订", "自动续期"], "租赁期满续租"),
    (["不可抗力", "地震", "火灾"], "不可抗力"),
    (["管辖", "诉讼", "仲裁", "争议解决"], "合同纠纷管辖"),
    (["利息", "月息", "年息"], "借款利息"),
    (["竞业", "保密"], "竞业限制 保密义务"),
    (["授权", "许可", "著作权", "专利"], "知识产权 许可"),
]


class QueryRewriter:
    def __init__(self, llm):
        self.llm = llm

    def rewrite(self, contract_text: str, contract_type: str) -> Tuple[List[str], str]:
        """返回 (改写query列表, 日志文本)。失败时返回 ([], 原因)，绝不抛异常中断检索。"""
        if not config.QUERY_REWRITE_ENABLED:
            return [], "开关关闭"
        from multi_agents import performance as perf_mod
        try:
            with perf_mod.llm_purpose("大模型·Query改写"):
                raw = self.llm.chat(REWRITE_SYSTEM,
                                    f"合同类型：{contract_type}\n合同文本（节选）：\n"
                                    f"\"\"\"{contract_text[:4000]}\"\"\"")
            m = re.search(r"\[[\s\S]*\]", raw)
            if not m:
                return self._keyword_fallback(contract_text), "LLM输出不可解析，关键词兜底"
            arr = json.loads(m.group(0))
            queries = [str(q).strip() for q in arr if str(q).strip()][: config.QUERY_REWRITE_MAX]
            if not queries:
                return self._keyword_fallback(contract_text), "LLM返回空列表，关键词兜底"
            return queries, f"LLM改写成功（{len(queries)}条）"
        except Exception as e:
            return self._keyword_fallback(contract_text), f"改写异常，关键词兜底：{e}"

    @staticmethod
    def _keyword_fallback(contract_text: str) -> List[str]:
        """确定性兜底改写：命中合同正文的法律关键词 → '民法典 + 概念' query组合"""
        out = []
        for kws, concept in _KEYWORD_DOMAINS:
            if any(k in contract_text for k in kws):
                out.append(f"民法典 {concept}")
            if len(out) >= config.QUERY_REWRITE_MAX:
                break
        return out
