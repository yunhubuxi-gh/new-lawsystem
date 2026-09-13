# -*- coding: utf-8 -*-
"""
误报归因分析脚本（独立新增，不修改基线评测脚本 run_eval.py）
================================================================
用途：复用 run_eval 的标注匹配函数（load_annotations/_article_hit/match_traps），
      以完全相同的口径跑全量测试合同，额外保存【每条报告条目的完整内容 + 是否命中标注】，
      供误报三类归因（中性条款过度解读 / 重复检出 / 阈值过松）人工与自动分析。

用法：
    python evaluation/fp_analysis.py --tag before   # 优化前基线（全量）
    python evaluation/fp_analysis.py --tag after    # 优化后复测
    python evaluation/fp_analysis.py --tag before --only 租房   # 按关键词过滤

输出：
    evaluation/results/eval_fp_<tag>_<时间戳>.json
      summary：与 run_eval 完全相同的指标口径（另附 20份标注合同口径 miss20 系列，
               剔除无标注的"自测_租房合同_8处风险.txt"，消除测量伪影）
      contracts：每份合同的逐条报告条目（含 trap_hit 布尔）与重复检出标记（dup_of）

说明：本脚本只读不改任何业务模块；dispatch 走真实链路（评测前清空审查缓存）。
"""
import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "evaluation"))

from run_eval import load_annotations, match_traps  # noqa: E402  （匹配口径与基线一致）

CONTRACT_DIR = ROOT / "test_contracts"
RESULTS_DIR = ROOT / "evaluation" / "results"
UNANNOTATED = {"自测_租房合同_8处风险.txt"}  # 无标注合同：计入官方口径，另附剔除口径


def _span_sim(a: str, b: str) -> float:
    """与 contract_review._span_sim 相同的4-gram包含率（归因用，独立实现避免 import 业务模块）"""
    import re
    def norm(s):
        return re.sub(r"[\s，。、；：“”‘’（）()\[\]【】《》.,;:\"'—\-]", "", s or "")
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return 0.0
    ga = {na[i:i + 4] for i in range(0, max(len(na) - 3, 0))} if len(na) > 3 else {na}
    gb = {nb[i:i + 4] for i in range(0, max(len(nb) - 3, 0))} if len(nb) > 3 else {nb}
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / min(len(ga), len(gb))


def run(tag: str, only: str = ""):
    annotations = load_annotations()
    files = sorted(CONTRACT_DIR.glob("*.txt"))
    if only:
        files = [f for f in files if only in f.name]

    from multi_agents.router_agent import RouterAgent
    from multi_agents import review_cache as rcache
    router = RouterAgent()
    removed, _ = rcache.clear(clear_all=True)
    if removed:
        print(f"（评测前已清空审查缓存 {removed} 份）")

    print(f"=" * 74)
    print(f"🔍 误报归因分析（tag={tag}）：共 {len(files)} 份合同 ｜ {datetime.now():%Y-%m-%d %H:%M:%S}")
    print(f"{'=' * 74}")

    total_traps = hit_traps = 0
    total_clauses = unmatched_clauses = 0
    t20_traps = t20_hit = t20_clauses = t20_unmatched = 0
    n_blocked = n_ok = 0
    durations = []
    per_contract = []

    for i, f in enumerate(files, 1):
        ann = annotations.get(f.name, {})
        traps = ann.get("traps", [])
        our_role = ann.get("our_role", "甲方")
        contract_text = f.read_text(encoding="utf-8", errors="ignore")
        t0 = time.perf_counter()
        err = None
        try:
            out = router.dispatch("请审查该文书风险", mode="A", doc_name=f.name,
                                  doc_text=contract_text, our_role=our_role)
        except Exception as e:
            out, err = None, f"评测调用异常：{e}"
        dur = round(time.perf_counter() - t0, 1)
        durations.append(dur)

        row = {"file": f.name, "annotated_traps": len(traps), "duration_sec": dur}
        if out is None or (out.data or {}).get("review_error"):
            n_blocked += 1
            row.update({"blocked": True, "error": err or (out.data or {}).get("review_error")})
            print(f"[{i}/{len(files)}] ⛔ {f.name}｜被拦截｜{dur}s")
        else:
            n_ok += 1
            clauses = out.data.get("clauses", [])
            hit_n, missed, clause_hit = match_traps(clauses, traps)
            # 重复检出标记：与前面任一条目4-gram包含率≥0.6 视为疑似重复（归因②的自动线索）
            dup_of = []
            norms = [(c.get("quoted_span") or c.get("clause_text") or "") for c in clauses]
            for j in range(len(clauses)):
                dup = ""
                for k in range(j):
                    if _span_sim(norms[j], norms[k]) >= 0.6:
                        dup = f"风险{k + 1}"
                        break
                dup_of.append(dup)
            detailed = []
            for j, c in enumerate(clauses):
                detailed.append({**c, "_idx": j + 1, "trap_hit": bool(clause_hit[j]),
                                 "dup_of": dup_of[j]})
            # 官方口径累计
            total_traps += len(traps)
            hit_traps += hit_n
            total_clauses += len(clauses)
            unmatched_clauses += sum(1 for h in clause_hit if not h)
            # 20份标注合同口径（剔除无标注自测合同，消除测量伪影）
            if f.name not in UNANNOTATED:
                t20_traps += len(traps)
                t20_hit += hit_n
                t20_clauses += len(clauses)
                t20_unmatched += sum(1 for h in clause_hit if not h)
            row.update({"blocked": False, "clauses": len(clauses),
                        "trap_hits": hit_n, "traps_missed": missed,
                        "unmatched_clauses": sum(1 for h in clause_hit if not h),
                        "clauses_detail": detailed})
            fp_list = [f"风险{j + 1}" for j, h in enumerate(clause_hit) if not h]
            print(f"[{i}/{len(files)}] ✅ {f.name}｜标注{len(traps)} 命中{hit_n}"
                  f"｜报告{len(clauses)}条(未匹配{row['unmatched_clauses']}:{','.join(fp_list) or '-'})"
                  f"｜{dur}s" + (f"｜漏检:{','.join(missed)}" if missed else ""))
        per_contract.append(row)

    recall = round(hit_traps / total_traps * 100, 1) if total_traps else 0.0
    false_rate = round(unmatched_clauses / total_clauses * 100, 1) if total_clauses else 0.0
    block_rate = round(n_blocked / len(files) * 100, 1) if files else 0.0
    avg_dur = round(sum(durations) / len(durations), 1) if durations else 0.0
    r20 = round(t20_hit / t20_traps * 100, 1) if t20_traps else 0.0
    f20 = round(t20_unmatched / t20_clauses * 100, 1) if t20_clauses else 0.0
    summary = {
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "tag": tag, "contracts": len(files),
        "risk_recall_pct": recall, "risk_false_positive_pct": false_rate,
        "guard_block_rate_pct": block_rate, "avg_duration_sec": avg_dur,
        "total_annotated": total_traps, "total_hit": hit_traps,
        "total_report_clauses": total_clauses, "total_unmatched": unmatched_clauses,
        # 20份标注合同口径（可比误报率）
        "miss20_recall_pct": r20, "miss20_false_positive_pct": f20,
        "miss20_report_clauses": t20_clauses, "miss20_unmatched": t20_unmatched,
    }
    print(f"\n📈 官方口径：召回{recall}%｜误报{false_rate}%｜Guard拦截{block_rate}%｜均耗时{avg_dur}s")
    print(f"📈 标注20份口径：召回{r20}%｜误报{f20}%（剔除无标注自测合同的测量伪影）")

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = RESULTS_DIR / f"eval_fp_{tag}_{datetime.now():%Y%m%d_%H%M%S}.json"
    out_path.write_text(json.dumps({"summary": summary, "contracts": per_contract},
                                   ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"结果已保存：{out_path}")
    return out_path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="run", help="标记：before/after")
    ap.add_argument("--only", default="", help="按文件名关键词过滤")
    args = ap.parse_args()
    run(tag=args.tag, only=args.only)
