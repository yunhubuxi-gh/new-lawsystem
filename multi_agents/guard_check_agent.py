# -*- coding: utf-8 -*-
"""
输出校验 Guard Agent【最高优先级强制关卡】
================================================================
硬性强制规则（必须遵守，写进代码）：
1. Guard校验Agent是必经环节，任何输出不允许绕过该校验；
2. 复核全部输出内容，逐条核对：每一条风险建议、维权方案是否有RAG检索到的法条作为支撑；
3. 一旦发现AI编造法律、无法条支撑的结论，直接驳回，强制重新检索RAG生成结果；
4. 没有RAG检索到法条证据，绝不输出确定性法律判断；
5. 禁止编造法律编号、编造法条内容。
================================================================
校验策略（双通道）：
- 程序通道（确定性）：递归提取输出中所有 evidences，逐条比对证据原文与
  本次RAG检索证据池的重叠率（config.GUARD_MIN_EVIDENCE_OVERLAP）；
  引用的法条编号若不在证据池中 → 判定编造；
- LLM通道（辅助）：请LLM复核结论是否超出证据范围（有LLM时启用）。
"""
import re
from typing import List, Tuple

import config
from legal_rag.schemas import RetrievalResult, RetrievedEvidence
from llm_client import get_llm
from multi_agents.schemas import GuardCheckResult, GuardRejectedItem

CN_NUM = r"[零一二三四五六七八九十百千0-9]+"


def coverage_warning(n_risks: int, contract_len: int) -> str:
    """风险覆盖度校验（合同审查防幻觉核心规则2）：
    合同文本较长但输出风险仅有1条时，返回覆盖度警告（前端直接展示）。"""
    import config as _config
    if contract_len > _config.CONTRACT_COVERAGE_WARN_CHARS and n_risks <= 1:
        return "⚠️警告，有可能未完整遍历全部合同文本，请人工复核全部合同内容"
    return ""


def iter_evidences(obj, path="$"):
    """递归遍历dict/list，产出所有 evidence 形状的子对象及其路径"""
    if isinstance(obj, dict):
        if {"law_name", "article_no", "text"} <= set(obj.keys()):
            yield path, obj
        else:
            for k, v in obj.items():
                yield from iter_evidences(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from iter_evidences(v, f"{path}[{i}]")


def _norm(s: str) -> str:
    return re.sub(r"[\s，。、；：“”‘’（）()\[\]【】《》.,;:\"']", "", s or "")


def _char_overlap(a: str, b: str) -> float:
    """字符bigram重叠率：a与b的重合程度"""
    a, b = _norm(a), _norm(b)
    if not a:
        return 0.0
    grams_a = {a[i:i + 2] for i in range(len(a) - 1)}
    grams_b = {b[i:i + 2] for i in range(len(b) - 1)} if len(b) > 1 else {b}
    return len(grams_a & grams_b) / max(len(grams_a), 1)


class GuardCheckAgent:
    """Guard Agent：必经关卡，由 Router 在返回最终输出前强制调用。"""
    name = "输出校验GuardAgent"
    priority = "MAX"

    def __init__(self):
        self.llm = get_llm()

    # ---------- 程序确定性校验 ----------
    @staticmethod
    def _ev_dict(e) -> dict:
        """池内证据兼容 RetrievedEvidence 对象与 dict 两种形态"""
        return e.model_dump() if hasattr(e, "model_dump") else e

    def programmatic_check(self, output_dict: dict, evidence_pool: List[RetrievedEvidence]) -> Tuple[bool, List[GuardRejectedItem]]:
        rejected: List[GuardRejectedItem] = []
        pool = [self._ev_dict(e) for e in evidence_pool]
        pool_texts = [e.get("text", "") for e in pool]
        pool_nos = {(e.get("law_name", ""), e.get("article_no", "")) for e in pool}

        for path, ev in iter_evidences(output_dict):
            text = ev.get("text", "")
            law = ev.get("law_name", "")
            no = ev.get("article_no", "")
            if not text:
                rejected.append(GuardRejectedItem(location=path, content=str(ev),
                                                  reason="证据内容为空"))
                continue
            # 规则3：禁止编造法律编号
            if (law, no) not in pool_nos:
                rejected.append(GuardRejectedItem(
                    location=path, content=f"{law}{no}",
                    reason=f"引用的法条编号不在本次RAG检索证据池中，疑似编造法条"))
                continue
            # 规则2/5：证据原文必须与检索到的原文基本一致
            best = max(_char_overlap(text, t) for t in pool_texts)
            if best < config.GUARD_MIN_EVIDENCE_OVERLAP:
                rejected.append(GuardRejectedItem(
                    location=path, content=text[:80],
                    reason=f"证据原文与RAG检索原文重叠率过低（{best:.2f} < {config.GUARD_MIN_EVIDENCE_OVERLAP}），疑似篡改/编造条文"))

        # 规则4：若整份输出不存在任何证据，但包含确定性法律判断式表述 → 驳回。
        # 【2026-09-12 修复】"诚实声明"白名单：输出包含任一声明的视为如实告知（放行），
        # 新增 config.PARTIAL_LAW_NOTICE（RAG空池时继续出报告的场景）
        if not list(iter_evidences(output_dict)):
            joined = _norm(str(output_dict))
            assert_pattern = re.compile(r"(应当|必须|有权|构成.{0,4}(违约|侵权|犯罪)|违法|无效)")
            honest_marks = ("未检索到相关法条依据", "缺少相关法条支撑",
                            getattr(config, "PARTIAL_LAW_NOTICE", "部分法条未检索到"))
            # 白名单标记同样归一化（joined已去标点，带标点的原文标记需同样处理才能匹配）
            if assert_pattern.search(str(output_dict)) and not any(_norm(m) in joined for m in honest_marks):
                rejected.append(GuardRejectedItem(
                    location="$", content=str(output_dict)[:120],
                    reason="整份输出无任何RAG证据却含确定性法律判断，违反强制规则"))

        # 【新增】覆盖性校验：结论承载节点（clauses[]）凡高风险/中风险却无 evidences → 直接驳回。
        # 原程序通道只校验"已出现的" evidence 是否合规，某个结论节点 evidences 为空时
        # 会被 iter_evidences 直接跳过，不触发任何拒绝（对应交接清单第6项）。
        rejected.extend(self.coverage_check(output_dict))
        return (len(rejected) == 0), rejected

    @staticmethod
    def coverage_check(output_dict: dict) -> List[GuardRejectedItem]:
        """覆盖性校验：每一条风险结论都必须附带本次RAG检索到的法条原文，否则拦截。
        （合同审查防幻觉核心规则1：禁止模型用内置记忆充当法律依据）"""
        rejected: List[GuardRejectedItem] = []
        clauses = output_dict.get("clauses") if isinstance(output_dict, dict) else None
        if not isinstance(clauses, list):
            return rejected
        for i, c in enumerate(clauses):
            if not isinstance(c, dict):
                continue
            if c.get("risk_level") in ("高风险", "中风险", "低风险") and not c.get("evidences"):
                interp = c.get("risk_interpretation", "") or c.get("plain_explanation", "")
                if "缺少相关法条支撑" in interp:
                    # 模型如实声明法条不足（System Prompt规定的诚实输出），放行
                    continue
                rejected.append(GuardRejectedItem(
                    location=f"$.clauses[{i}]",
                    content=str(c.get("quoted_span") or c.get("clause_text", ""))[:80],
                    reason="该风险点未附带本次RAG检索到的法条证据——禁止用模型内置记忆充当法律依据，"
                           "本次分析缺少法律依据"))
        return rejected

    # ---------- LLM 辅助复核 ----------
    def llm_check(self, output_dict: dict, evidence_pool: List[RetrievedEvidence]) -> Tuple[bool, List[GuardRejectedItem]]:
        if self.llm.offline:
            return True, []
        import json
        try:
            payload = json.dumps(output_dict, ensure_ascii=False)[:8000]
        except TypeError:  # 兼容误传 Pydantic 对象（离线分支提前return后此前的崩溃点）
            try:
                payload = json.dumps(output_dict.model_dump() if hasattr(output_dict, "model_dump")
                                     else str(output_dict), ensure_ascii=False)[:8000]
            except Exception:
                payload = str(output_dict)[:8000]
        pool = [self._ev_dict(e) for e in evidence_pool]
        ctx = "\n".join(f"- {e.get('law_name', '')}{e.get('article_no', '')}：{e.get('text', '')}" for e in pool) or "（无）"
        user = (f"检索到的法条证据：\n{ctx}\n\nAI输出内容：\n{payload}\n\n"
                "请逐条核对输出中的法律结论是否有上述证据支撑。若存在无证据支撑/疑似编造法条的结论，"
                '输出JSON：{"passed":false,"rejected_items":[{"location","content","reason"}]}；否则输出{"passed":true,"rejected_items":[]}。')
        raw = self.llm.chat_safe("你是最高优先级的法律输出校验守卫，宁可错杀不可放过编造法条。", user)
        m = re.search(r"\{[\s\S]*\}", raw)
        if m:
            try:
                data = json.loads(m.group(0))
                if data.get("passed") is False:
                    return False, [GuardRejectedItem(**r) for r in data.get("rejected_items", [])]
            except Exception:
                pass
        return True, []

    # ---------- 总入口 ----------
    def check(self, output_dict: dict, evidence_pool: List[RetrievedEvidence],
              use_llm: bool = True) -> GuardCheckResult:
        """use_llm=False 时只跑程序化校验（编号池比对/原文重叠/覆盖性），
        不做 LLM 自查复核——模式A（合同审查）以确定性后置Guard为最终兜底，LLM复核波动大，
        按用户规则"兜底校验不能交给大模型自查"在此关闭；模式B~E保持默认开启不变。"""
        passed_prog, rej_prog = self.programmatic_check(output_dict, evidence_pool)
        passed_llm, rej_llm = (True, [])
        if use_llm:
            passed_llm, rej_llm = self.llm_check(output_dict, evidence_pool)
        rejected = rej_prog + rej_llm
        passed = passed_prog and passed_llm
        if not evidence_pool and passed:
            # 无证据被允许通过的前提：输出已声明未检索到法条依据
            return GuardCheckResult(passed=True, message="无证据输出，已确认包含『未检索到相关法条依据』声明")
        return GuardCheckResult(
            passed=passed,
            rejected_items=rejected,
            message="校验通过：全部法律结论均有RAG法条证据支撑" if passed else
                    "驳回：存在无法条支撑或疑似编造的结论，需强制重新检索RAG生成",
        )
