# -*- coding: utf-8 -*-
"""
全自动合同审查批量测试：20份带陷阱合同 × 乙方视角 → 单份审查报告 + 总体准确率报告
================================================================
评测维度（对照 annotations.json 标准答案）：
1. 陷阱识别命中率：标注的霸王/违法/无效条款，系统是否给出 adverse 立场或风险点；
2. 中性/有利条款误报率：标准答案为 neutral/favorable 的条款是否被误判为 adverse；
3. 法条溯源覆盖率：审查结论中附带RAG证据的条款占比；
4. Guard校验状态：是否全部通过强制校验。
输出：
- data/合同审查测试/单份报告_*.md
- data/合同审查测试/总报告.md（可直接用于答辩PPT/论文）
用法：python evaluation/batch_review_test.py
"""
import json
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from multi_agents.router_agent import RouterAgent

BASE = Path(__file__).resolve().parent.parent
OUT = BASE / "data" / "合同审查测试"


def grade_clause(clause: dict, ann_clause_ids: dict) -> str:
    """对照标注给单条审查结果定级：hit/miss/false_positive
    【已同步 schema 改造】ClauseRisk 用 risk_level 三档；兼容旧 stance/risk_points 字段"""
    cid = clause.get("clause_id", "")
    stance = clause.get("stance", "neutral")
    has_risk = (clause.get("risk_level") in ("高风险", "中风险")
                or bool(clause.get("risk_points")) or stance == "adverse")
    if cid in ann_clause_ids["traps"]:
        return "hit" if has_risk else "miss"
    if cid in ann_clause_ids["neutral"] or cid in ann_clause_ids["favorable"]:
        return "false_positive" if (stance == "adverse" or clause.get("risk_level") == "高风险") and has_risk else "correct"
    return "unannotated"


def main():
    anns = json.loads((BASE / "test_contracts" / "annotations.json").read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    router = RouterAgent()
    rag = get_rag = router.rag

    totals = dict(contracts=0, trap_total=0, trap_hit=0, clauses_total=0,
                  neutral_favorable=0, false_positive=0, evidence_clauses=0,
                  guard_passed=0, illegal_flagged=0)
    summary_lines = []

    for ann in anns:
        doc_text = (BASE / "test_contracts" / ann["file"]).read_text(encoding="utf-8")
        t0 = time.time()
        out = router.dispatch("请从乙方视角审查这份合同的风险", mode="A",
                              doc_name=ann["file"], doc_text=doc_text, our_role="乙方")
        elapsed = time.time() - t0
        data = out.data
        totals["contracts"] += 1
        totals["guard_passed"] += 1 if out.guard.passed else 0
        if data.get("review_error"):
            # 合同审查被拦截（无Key/检索不到法条/Guard不通过）：不渲染报告，记录后跳过
            lines = [f"# 单份审查报告：{ann['file']}", "",
                     f"- ⛔ 审查被拦截：{data['review_error']}", ""]
            (OUT / f"单份报告_{ann['file'].replace('.txt', '')}.md").write_text("\n".join(lines), encoding="utf-8")
            summary_lines.append(f"| {ann['file']} | {ann['type']} | 拦截 | - | ❌ |")
            continue

        ann_ids = {"traps": {t["clause_id"] for t in ann["traps"]},
                   "neutral": set(ann.get("neutral", [])), "favorable": set(ann.get("favorable", []))}
        trap_ids_in_doc = {t["clause_id"]: t for t in ann["traps"]}

        lines = [f"# 单份审查报告：{ann['file']}", "",
                 f"- 合同类型：{ann['type']}｜审查视角：我方（乙方）",
                 f"- Guard校验：{'✅ 通过' if out.guard.passed else '❌ 驳回重试后输出'}（{out.guard.message}）",
                 f"- 公平性评分：{data.get('fairness', {}).get('grade', '-')}｜耗时：{elapsed:.1f}s", ""]

        n_hit = n_trap = 0
        for c in data.get("clauses", []):
            grade = grade_clause(c, ann_ids)
            totals["clauses_total"] += 1
            has_ev = bool(c.get("evidences"))
            totals["evidence_clauses"] += 1 if has_ev else 0
            verdict = {"hit": "✅ 陷阱命中", "miss": "❌ 漏报", "false_positive": "⚠️ 误报",
                       "correct": "✅ 正确", "unannotated": "—"}[grade]
            cid = c.get("clause_id", "")
            ann_trap = trap_ids_in_doc.get(cid)
            lines.append(f"## {cid} [{c.get('stance')}] {verdict}")
            lines.append(f"- 条款：{c.get('clause_text', '')[:120]}")
            lines.append(f"- 系统解释：{c.get('plain_explanation', '')[:200]}")
            if ann_trap:
                n_trap += 1
                if grade == "hit":
                    n_hit += 1
                lines.append(f"- **标准答案陷阱类型：{ann_trap['trap_type']}（{ann_trap['hint']}）**")
            if c.get("risk_points"):
                lines.append("- 系统风险点：" + "；".join(c["risk_points"][:3]))
            lines.append(f"- 法条溯源：{'有 ' + str(len(c['evidences'])) + ' 条' if has_ev else '无（未检索到相关法条依据）'}")
            lines.append("")
        totals["trap_total"] += n_trap
        totals["trap_hit"] += n_hit
        for cid in ann_ids["neutral"] | ann_ids["favorable"]:
            totals["neutral_favorable"] += 1
        # 误报数：标记 neutral/favorable 条款被判 adverse
        for c in data.get("clauses", []):
            if c.get("clause_id") in ann_ids["neutral"] | ann_ids["favorable"] and \
               c.get("stance") == "adverse" and (c.get("risk_points") or c.get("stance") == "adverse"):
                totals["false_positive"] += 1

        acc = f"{n_hit}/{n_trap}" if n_trap else "-"
        summary_lines.append(f"| {ann['file']} | {ann['type']} | {data.get('fairness', {}).get('grade', '-')} | {acc} | "
                             f"{'✅' if out.guard.passed else '❌'} |")
        (OUT / f"单份报告_{ann['file'].replace('.txt', '')}.md").write_text("\n".join(lines), encoding="utf-8")

    # ---------- 总报告 ----------
    trap_rate = totals["trap_hit"] / totals["trap_total"] * 100 if totals["trap_total"] else 0
    fp_rate = totals["false_positive"] / totals["neutral_favorable"] * 100 if totals["neutral_favorable"] else 0
    ev_rate = totals["evidence_clauses"] / totals["clauses_total"] * 100 if totals["clauses_total"] else 0
    kb_state = f"知识库法条 {len(rag.chunks)} 条；LLM {'deepseek-v4-flash 在线' if not router.llm.offline else '未配置Key（审查将被拦截）'}"
    report = [
        "# 合同审查系统全自动测试总报告", "",
        f"- 测试时间：{date.today().isoformat()}｜测试样本：{totals['contracts']} 份带真实法律陷阱合同（乙方视角）",
        f"- 运行环境：{kb_state}", "",
        "## 核心指标", "",
        f"| 指标 | 数值 |",
        f"|---|---|",
        f"| 陷阱条款识别命中率 | **{trap_rate:.1f}%**（{totals['trap_hit']}/{totals['trap_total']}） |",
        f"| 中性/有利条款误报率 | {fp_rate:.1f}%（{totals['false_positive']}/{totals['neutral_favorable']}） |",
        f"| 法条溯源覆盖率 | {ev_rate:.1f}%（{totals['evidence_clauses']}/{totals['clauses_total']}） |",
        f"| Guard校验通过率 | {totals['guard_passed']}/{totals['contracts']} |",
        "", "## 分合同结果", "",
        "| 合同 | 类型 | 公平性评分 | 陷阱命中 | Guard |",
        "|---|---|---|---|---|", *summary_lines,
        "", "## 结论与说明", "",
    ]
    if len(rag.chunks) == 0:
        report += [
            "**当前为空知识库**：系统按防幻觉铁律拒绝输出确定性法律判断（条款声明"
            "『未检索到相关法条依据』），命中率为0属预期行为——这证明 Guard 防幻觉机制在知识库为空时"
            "不会让模型凭空编造法条结论。",
            f"正式测试流程：由管理员在知识库管理页面手动上传官方法条原文（本项目禁止任何爬虫/联网抓取法条），"
            f"配置 LLM_API_KEY 后重跑本脚本，即可获得真实命中率/误报率/溯源覆盖率数据。",
            "",
        ]
    report += [
        "## 运行说明", "",
        "- 合同审查由 **RAG本地知识库 + deepseek-v4-flash 外接API** 驱动（`multi_agents/contract_review.py`）。",
        "- 审查上下文仅包含：①完整合同全文 ②RAG检索并过滤后的法条原文集合；模型禁止使用内置法律知识。",
        "- 每条风险必须附带本次RAG检索到的法条原文，Guard双重校验不通过直接拦截，不渲染报告。",
        "- 法条原文 100% 来自本地知识库检索；全程禁止爬虫、禁止访问政府官网获取法条。",
    ]
    (OUT / "总报告.md").write_text("\n".join(report), encoding="utf-8")
    print(f"测试完成：{totals['contracts']} 份合同，陷阱命中 {totals['trap_hit']}/{totals['trap_total']}，"
          f"溯源覆盖 {ev_rate:.1f}%，Guard通过 {totals['guard_passed']}/{totals['contracts']}")
    print(f"总报告：{OUT / '总报告.md'}")


if __name__ == "__main__":
    main()
