# -*- coding: utf-8 -*-
"""
复检对比（「审查→修改→复检」方案·第2步）
================================================================
场景：用户拿着上次的历史审查报告，上传对方修改后的合同版本重新审查，
本模块把新旧两次审查结果做条款级对比，输出三色结论：
  ✅ 已修复  —— 上版有风险的条款，其原文在新版合同中已消失（修改被采纳）
  ⚠️ 仍未解决 —— 上版风险在新版中仍存在（对方未采纳，或本次审查仍标出同类风险）
  🔴 新增风险 —— 新版中新出现、且被本次审查标出的风险条款（谈判中对方夹带私货）

纯逻辑模块（不依赖streamlit），匹配复用审查链路的4-gram片段相似度思路，
可完全离线自测；不改任何审查/Guard/埋点逻辑。
"""
import re
from typing import Dict, List, Optional

_NORM_RE = re.compile(r"[\s，。、；：“”‘’（）()\[\]【】《》.,;:\"'—\-]")
_SIM_THRESHOLD = 0.55  # 片段4-gram相似度≥该值视为"同一风险在新版中仍被标出"


def _norm(s: str) -> str:
    return _NORM_RE.sub("", s or "")


def _sim(a: str, b: str) -> float:
    """4-gram包含率（与 contract_review._span_sim 同思路）：a相对b的片段重合度"""
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return 0.0
    ga = {na[i:i + 4] for i in range(max(len(na) - 3, 1))} if len(na) > 3 else {na}
    gb = {nb[i:i + 4] for i in range(max(len(nb) - 3, 1))} if len(nb) > 3 else {nb}
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / min(len(ga), len(gb))


def _brief(c: dict) -> dict:
    """提取条款的关键展示字段"""
    evs = c.get("evidences") or []
    return {
        "clause_id": c.get("clause_id", ""),
        "risk_level": c.get("risk_level", ""),
        "risk_type": c.get("risk_type", ""),
        "quoted_span": (c.get("quoted_span") or c.get("clause_text") or "")[:120],
        "risk_interpretation": c.get("risk_interpretation", ""),
        "suggestion": c.get("suggestion", ""),
        "position": c.get("position", ""),
        "laws": sorted({f"{e.get('law_name', '')}{e.get('article_no', '')}" for e in evs}),
    }


def compare_reports(old_clauses: List[dict], new_clauses: List[dict],
                    new_original_text: str) -> Dict:
    """新旧两次审查的条款级对比。
    old_clauses：历史审查报告的clauses；new_clauses：修改后版本重新审查的clauses；
    new_original_text：修改后合同原文（用于判断旧风险片段是否仍存在）。
    返回 {"fixed": [...], "unresolved": [...], "new_risks": [...], "stats": {...}}"""
    old_clauses = old_clauses or []
    new_clauses = new_clauses or []
    norm_new_text = _norm(new_original_text or "")

    # ① 旧风险 → 新报告条款 匹配（相似度贪心，一对一本）
    old_to_new: Dict[int, int] = {}
    used_new = set()
    for oi, oc in enumerate(old_clauses):
        os_ = (oc.get("quoted_span") or oc.get("clause_text") or "").strip()
        best, best_j = 0.0, None
        for j, nc in enumerate(new_clauses):
            if j in used_new:
                continue
            ns_ = (nc.get("quoted_span") or nc.get("clause_text") or "")
            s = _sim(os_, ns_)
            if s > best:
                best, best_j = s, j
        if best_j is not None and best >= _SIM_THRESHOLD:
            old_to_new[oi] = best_j
            used_new.add(best_j)

    # ② 旧风险逐条定色
    fixed: List[dict] = []
    unresolved: List[dict] = []
    for oi, oc in enumerate(old_clauses):
        os_ = (oc.get("quoted_span") or oc.get("clause_text") or "").strip()
        item = _brief(oc)
        if oi in old_to_new:
            item["note"] = "本次审查在新版中仍标出同类风险（对方未采纳修改）"
            item["new_clause"] = _brief(new_clauses[old_to_new[oi]])
            unresolved.append(item)
            continue
        n_os = _norm(os_)
        if n_os and n_os in norm_new_text:
            item["note"] = "风险原文仍存在于新版合同中，但本次审查未单独标出（建议人工复核）"
            unresolved.append(item)
        else:
            item["note"] = "原风险条款在新版合同中已不存在"
            fixed.append(item)

    # ③ 新版中未被旧风险匹配到的条款 → 新增风险
    new_risks = [_brief(new_clauses[j]) for j in range(len(new_clauses)) if j not in used_new]

    return {
        "fixed": fixed,
        "unresolved": unresolved,
        "new_risks": new_risks,
        "stats": {
            "old_total": len(old_clauses),
            "new_total": len(new_clauses),
            "fixed": len(fixed),
            "unresolved": len(unresolved),
            "new_risks": len(new_risks),
        },
    }


def summary_advice(result: Dict) -> str:
    """根据对比结果生成一句纯模板的协商建议（不调用LLM）"""
    st = result["stats"]
    if st["old_total"] == 0:
        return "历史记录中没有可对比的风险条目，建议直接查看本次完整审查报告。"
    parts = [f"对方采纳了 {st['fixed']} 处修改" if st["fixed"] else "对方未采纳任何修改"]
    if st["unresolved"]:
        parts.append(f"仍有 {st['unresolved']} 处风险未解决（建议在下一轮协商中坚持要求修改，可结合历史报告中的修改建议与法条依据）")
    if st["new_risks"]:
        parts.append(f"并新增了 {st['new_risks']} 处风险（请重点警惕对方夹带的条款）")
    if st["unresolved"] == 0 and st["new_risks"] == 0:
        return "🎉 对方已采纳全部修改建议，且未发现新增风险，本版合同风险状况明显改善（仍建议通读全文确认）。"
    return "，".join(parts) + "。"
