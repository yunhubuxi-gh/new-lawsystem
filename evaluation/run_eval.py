# -*- coding: utf-8 -*-
"""
自动量化评测回归脚本（P0-2）
================================================================
用途：一键批量运行整套合同审查链路（test_contracts/*.txt），
输出核心指标：风险点召回率 / 风险误报率 / Guard拦截率 / 单份合同平均耗时。

用法：
    python evaluation/run_eval.py                          # 全量20份
    python evaluation/run_eval.py --limit 3                # 只跑前3份（快速冒烟）
    python evaluation/run_eval.py --compare latest         # 与最近一次结果对比
    python evaluation/run_eval.py --compare <结果json文件名>

每次运行结果存入 evaluation/results/eval_<时间戳>.json，
--compare 时同时打印与基线的差值，用于修改Prompt/Guard参数/性能开关/知识库后
做前后指标对比，避免审查效果悄悄滑坡。

指标口径：
- 风险点召回率：标注traps中，被模型报告条目按"条款号命中"识别的比例
  （命中=报告条目的原文片段/位置/条款文本中精确出现该标注条款号，如"第四条"）；
- 风险误报率：模型报告条目中，未命中任何标注traps的比例
  （注意：模型可能发现标注之外的真实风险，该指标偏高时需人工抽查确认）；
- Guard拦截率：被Guard/流水线拦截（review_error，无报告输出）的合同占比；
- 平均耗时：每份合同从提交到最终输出的端到端秒数（取自全链路耗时诊断）。
"""
import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config
from multi_agents.router_agent import RouterAgent
from multi_agents import performance as perf_mod

CONTRACT_DIR = ROOT / "test_contracts"
ANNOT_PATH = CONTRACT_DIR / "annotations.json"
RESULTS_DIR = ROOT / "evaluation" / "results"
BASELINE_PATH = RESULTS_DIR / "baseline_result.json"

# 中文条号边界：匹配"第X条"且其后不紧跟数字/中文数字字符（避免"第三条"误配"第十三条"）
_CN_NUM = r"零一二三四五六七八九十百千0-9〇"


def _article_hit(clause_id: str, text: str) -> bool:
    """条款号精确命中：text 中出现该"第X条"且未扩展为更长条号"""
    if not clause_id or not text:
        return False
    return re.search(re.escape(clause_id) + f"(?!{_CN_NUM})", text) is not None


def load_annotations() -> dict:
    data = json.loads(ANNOT_PATH.read_text(encoding="utf-8"))
    return {a["file"]: a for a in data}


def match_traps(report_clauses: list, traps: list) -> tuple:
    """返回 (命中trap数, 未命中trap列表, 报告条目是否命中列表)"""
    blobs = []
    for c in report_clauses:
        blob = " ".join(str(c.get(k, "")) for k in
                        ("quoted_span", "clause_text", "position", "risk_interpretation", "suggestion"))
        blobs.append(blob)
    hit_flags = [any(_article_hit(t["clause_id"], b) for b in blobs) for t in traps]
    hit_n = sum(hit_flags)
    missed = [t["clause_id"] for t, ok in zip(traps, hit_flags) if not ok]
    clause_hit = [any(_article_hit(t["clause_id"], b) for t in traps) for b in blobs]
    return hit_n, missed, clause_hit


def run(limit: int = 0, only: str = "", compare: str = "", save_baseline: bool = False):
    annotations = load_annotations()
    files = sorted(CONTRACT_DIR.glob("*.txt"))
    if only:
        files = [f for f in files if only in f.name]
    if limit:
        files = files[:limit]
    if not files:
        print("test_contracts/ 下没有匹配的测试合同")
        return

    router = RouterAgent()
    # 评测前清空审查结果缓存：缓存命中会跳过真实链路，使召回/耗时指标失真
    from multi_agents import review_cache as rcache
    removed, total = rcache.clear(clear_all=True)
    if removed:
        print(f"（评测前已清空审查缓存 {removed} 份，确保评测走真实审查链路）")
    print(f"=" * 74)
    print(f"📊 合同审查量化评测：共 {len(files)} 份合同 ｜ 开始时间 {datetime.now():%Y-%m-%d %H:%M:%S}")
    print(f"{'=' * 74}")

    total_traps = hit_traps = 0
    total_clauses = unmatched_clauses = 0
    n_blocked = n_ok = 0
    durations = []
    per_contract = []

    for i, f in enumerate(files, 1):
        ann = annotations.get(f.name, {})
        traps = ann.get("traps", [])
        our_role = ann.get("our_role", "甲方")
        contract_text = f.read_text(encoding="utf-8", errors="ignore")
        t0 = time.perf_counter()
        try:
            out = router.dispatch(f"请审查该文书风险", mode="A", doc_name=f.name,
                                  doc_text=contract_text, our_role=our_role)
        except Exception as e:
            out = None
            err = f"评测调用异常：{e}"
        dur = round(time.perf_counter() - t0, 1)
        durations.append(dur)

        row = {"file": f.name, "annotated_traps": len(traps), "duration_sec": dur}
        if out is None or out.data.get("review_error"):
            n_blocked += 1
            row.update({"blocked": True,
                        "error": (out.data.get("review_error") if out else err)})
            print(f"[{i}/{len(files)}] ⛔ {f.name}｜被拦截｜{dur}s｜{(row['error'] or '')[:60]}")
        else:
            n_ok += 1
            clauses = out.data.get("clauses", [])
            hit_n, missed, clause_hit = match_traps(clauses, traps)
            total_traps += len(traps)
            hit_traps += hit_n
            total_clauses += len(clauses)
            unmatched_clauses += sum(1 for h in clause_hit if not h)
            row.update({"blocked": False, "clauses": len(clauses),
                        "trap_hits": hit_n, "traps_missed": missed,
                        "unmatched_clauses": sum(1 for h in clause_hit if not h)})
            print(f"[{i}/{len(files)}] ✅ {f.name}｜标注{len(traps)}处 命中{hit_n}处"
                  f"｜报告{len(clauses)}条(未匹配{row['unmatched_clauses']})｜{dur}s"
                  + (f"｜漏检:{','.join(missed)}" if missed else ""))
        per_contract.append(row)

    # ---------- 汇总指标 ----------
    n_total = len(files)
    recall = round(hit_traps / total_traps * 100, 1) if total_traps else 0.0
    false_rate = round(unmatched_clauses / total_clauses * 100, 1) if total_clauses else 0.0
    block_rate = round(n_blocked / n_total * 100, 1) if n_total else 0.0
    avg_dur = round(sum(durations) / len(durations), 1) if durations else 0.0
    summary = {
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "contracts": n_total,
        "risk_recall_pct": recall,          # 风险点召回率
        "risk_false_positive_pct": false_rate,  # 风险误报率（未匹配报告条目占比）
        "guard_block_rate_pct": block_rate,     # Guard拦截率
        "avg_duration_sec": avg_dur,            # 平均处理耗时
        "total_annotated": total_traps, "total_hit": hit_traps,
        "total_report_clauses": total_clauses, "total_unmatched": unmatched_clauses,
        "active_optimize_plan": __import__("multi_agents.perf_tuning", fromlist=["x"]).active_plan().get("plan_id", "default"),
    }

    print(f"\n{'=' * 74}")
    print(f"📈 指标报告（{summary['time']}，共{n_total}份合同，当前优化方案：{summary['active_optimize_plan']}）")
    print(f"{'-' * 74}")
    print(f"  风险点召回率     ：{recall}%（标注{total_traps}处，命中{hit_traps}处）")
    print(f"  风险误报率       ：{false_rate}%（报告{total_clauses}条，其中{unmatched_clauses}条未命中标注）")
    print(f"  Guard拦截率      ：{block_rate}%（{n_blocked}/{n_total}份被拦截，无报告输出）")
    print(f"  平均处理耗时     ：{avg_dur}s/份（最长{max(durations) if durations else 0}s）")
    print(f"{'=' * 74}")
    print("说明：误报率按标注口径统计，报告条目未命中标注≠必然误报（模型可能发现标注外的真实风险），偏高时请人工抽查。")

    # ---------- 结果落盘 ----------
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_name = f"eval_{datetime.now():%Y%m%d_%H%M%S}.json"
    out_path = RESULTS_DIR / out_name
    out_path.write_text(json.dumps({"summary": summary, "contracts": per_contract},
                                   ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"结果已保存：{out_path}")

    # ---------- 基线固化（P0-续-2）----------
    if save_baseline:
        BASELINE_PATH.write_text(json.dumps({"summary": summary, "contracts": per_contract},
                                            ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"🏁 基线锚点已固化：{BASELINE_PATH}（后续评测将自动与本基线对比）")

    # ---------- 前后对比 ----------
    # 对比来源优先级：--compare 指定文件 > 本地基线 baseline_result.json（存在时自动对比）
    auto_baseline = BASELINE_PATH if (BASELINE_PATH.exists() and not save_baseline) else None
    if compare:
        base_path = _resolve_baseline(compare)
    elif auto_baseline:
        base_path = auto_baseline
        print(f"\n📉 自动与基线锚点对比（{base_path.name}，"
              f"{json.loads(base_path.read_text(encoding='utf-8'))['summary']['time']}）：")
    else:
        base_path = None
    if base_path and base_path != out_path:
        base = json.loads(base_path.read_text(encoding="utf-8"))["summary"]
        if not compare:
            pass  # 标题已在上方打印
        else:
            print(f"\n📉 与基线对比（{base_path.name}，{base['time']}）：")
        print(f"{'-' * 74}")
        for key, label, good_dir in [
            ("risk_recall_pct", "风险点召回率", 1),
            ("risk_false_positive_pct", "风险误报率", -1),
            ("guard_block_rate_pct", "Guard拦截率", -1),
            ("avg_duration_sec", "平均耗时(s)", -1),
        ]:
            delta = round(summary[key] - base[key], 1)
            arrow = "➕" if delta > 0 else ("➖" if delta < 0 else "＝")
            verdict = ""
            if delta:
                verdict = "（改善）" if delta * good_dir > 0 else "（⚠️恶化）"
            print(f"  {label:<12}: {base[key]} → {summary[key]}  {arrow}{abs(delta)} {verdict}")
        # 基线口径提示：合同数量不同时不具可比性
        if base.get("contracts") != summary.get("contracts"):
            print(f"  ⚠️ 注意：本次评测合同数（{summary['contracts']}）与基线（{base['contracts']}）不同，"
                  f"指标不具严格可比性，建议全量20份运行后对比。")


def _resolve_baseline(name: str) -> Path:
    if name == "latest":
        files = sorted(RESULTS_DIR.glob("eval_*.json"))
        # latest = 上一次的结果（当前运行刚生成的最后一个文件不算基线）
        return files[-2] if len(files) >= 2 else None
    p = RESULTS_DIR / name
    if p.exists():
        return p
    p = ROOT / name
    return p if p.exists() else None


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只评测前N份（0=全部）")
    ap.add_argument("--only", default="", help="按文件名关键词过滤")
    ap.add_argument("--compare", default="", help="与基线对比：latest 或 结果json文件名")
    ap.add_argument("--save-baseline", action="store_true",
                    help="将本次结果固化为基线锚点 baseline_result.json")
    args = ap.parse_args()
    run(limit=args.limit, only=args.only, compare=args.compare, save_baseline=args.save_baseline)
