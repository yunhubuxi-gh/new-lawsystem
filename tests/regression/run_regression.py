# -*- coding: utf-8 -*-
"""
全量回归测试执行器（tests/regression/run_regression.py）
================================================================
复用既有资源（不修改 evaluation 任何脚本）：
1. 模式A回归：子进程调用 evaluation/run_eval.py（风险召回率/误报率/Guard拦截率/
   单份平均耗时 的口径与原评测完全一致），解析其生成的 eval_<时间戳>.json；
2. 基线对比：与 evaluation/results/baseline_result.json 逐指标对比，
   指标明显退化（阈值见 DEGRADE_RULES）给出 ⚠️ 告警标记；
3. 模式B回归：3份复杂劳动/民事案情调用 /api/consult，
   校验维权路线结构化输出的正确性（案情定性/证据清单/分步路线/公共资源）。

用法：
  python tests/regression/run_regression.py              # 全量20份 + B模块3案
  python tests/regression/run_regression.py --limit 2    # 小规模验证（前2份 + B模块3案）
  python tests/regression/run_regression.py --no-b       # 只跑模式A
结果落盘 tests/regression/results/regression_results.{json,md}
================================================================
"""
import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "functional"))

RESULTS_DIR = Path(__file__).resolve().parent / "results"
EVAL_DIR = ROOT / "evaluation" / "results"
BASELINE_PATH = ROOT / "evaluation" / "results" / "baseline_result.json"

# 基线退化判定阈值（百分点差 / 倍数），可按后续迭代口径调整
DEGRADE_RULES = {
    "risk_recall_pct": {"direction": "lower_is_worse", "tolerance": 5.0},
    "risk_false_positive_pct": {"direction": "higher_is_worse", "tolerance": 10.0},
    "guard_block_rate_pct": {"direction": "higher_is_worse", "tolerance": 10.0},
    "avg_duration_sec": {"direction": "higher_is_worse", "ratio": 2.0},
}

# 模式B复杂案情回归用例（劳动2 + 民事1）
B_CASES = [
    {
        "id": "RB01_wage_injury",
        "desc": "复杂劳动案情：欠薪+未签合同+工伤未赔",
        "case_text": "我在一家家具厂干了两年，一直没有签劳动合同、没有缴社保。三个月前在车间操作推台锯时右手食指被锯伤，"
                     "厂里只垫付了首期手术费，后面的二次手术费和停工留薪期工资都不给了，还说我只是临时工不算工伤。"
                     "我有工友证言、考勤记录照片、医院诊断证明和住院记录。请问我该怎么维权？能认定工伤吗？",
    },
    {
        "id": "RB02_resign_noncompete",
        "desc": "复杂劳动案情：离职被扣提成+竞业限制无补偿",
        "case_text": "我在一家销售公司做销售主管，上个月提离职，公司批了，但扣发了我最后两个月的销售提成三万多元，"
                     "理由是客户回款没有到账。另外我入职时签了竞业限制协议，约定离职后两年内不得进入同行业，"
                     "但公司从来没给过任何竞业补偿金。我现在想去竞争对手公司工作，请问协议对我有约束力吗？被扣的提成怎么要回来？",
    },
    {
        "id": "RB03_renovation_deposit",
        "desc": "复杂民事案情：装修停工+定金+恶意增项",
        "case_text": "我和某装修公司签了全包装修合同，总价十八万，我付了定金三万和进度款六万。工期过半时装修公司突然停工，"
                     "说要我额外支付四万元'增项费'，否则就撤场。这些增项当初签合同时都没提过，合同里也没写。"
                     "现在房子停工一个月了，我公司催了多次无果。我想解除合同让他们退钱并赔偿损失，该怎么走程序？",
    },
]


def run_mode_a(limit: int) -> dict:
    """子进程执行原 evaluation/run_eval.py，返回其结果json（口径与原评测一致，零改动复用）。
    子进程 stdout 重定向到日志文件（管道捕获海量输出在 Windows 下会触发子进程栈溢出）"""
    before = set(EVAL_DIR.glob("eval_*.json"))
    cmd = [sys.executable, str(ROOT / "evaluation" / "run_eval.py")]
    if limit:
        cmd += ["--limit", str(limit)]
    print(f"[模式A回归] 执行：{' '.join(cmd)}")
    log_path = RESULTS_DIR / "run_eval_stdout.log"
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    with open(log_path, "w", encoding="utf-8", errors="replace") as log_f:
        proc = subprocess.run(cmd, cwd=str(ROOT), stdout=log_f,
                              stderr=subprocess.STDOUT)
    after = set(EVAL_DIR.glob("eval_*.json"))
    new_files = sorted(after - before, key=lambda p: p.stat().st_mtime)
    tail = ""
    try:
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-800:]
    except Exception:
        pass
    result = {"stdout_tail": tail, "returncode": proc.returncode,
              "stdout_log": str(log_path)}
    if not new_files:
        result["error"] = "run_eval 未生成结果文件"
        print(tail[-1500:] if tail else f"（无输出，returncode={proc.returncode}）")
        return result
    data = json.loads(new_files[-1].read_text(encoding="utf-8"))
    result["file"] = new_files[-1].name
    result["summary"] = data["summary"]
    result["contracts"] = data["contracts"]
    return result


def compare_baseline(summary: dict) -> list:
    """逐指标对比基线，退化给出告警标记"""
    if not BASELINE_PATH.exists():
        return [{"metric": "_", "note": "未找到基线文件 baseline_result.json，跳过对比"}]
    base = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))["summary"]
    out = []
    for metric, rule in DEGRADE_RULES.items():
        cur, ref = summary.get(metric), base.get(metric)
        if cur is None or ref is None:
            continue
        if rule["direction"] == "higher_is_worse":
            ratio = rule.get("ratio")
            degraded = (cur - ref > rule["tolerance"]) if "tolerance" in rule else \
                (ref > 0 and cur > ref * ratio)
            delta = f"+{cur - ref:.1f}" if metric != "avg_duration_sec" else f"{cur - ref:+.1f}s"
        else:
            degraded = ref - cur > rule["tolerance"]
            delta = f"{cur - ref:+.1f}"
        out.append({"metric": metric, "baseline": ref, "current": cur,
                    "degraded": degraded,
                    "note": ("⚠️ 退化" if degraded else "✅ 未明显退化") + f"（差值 {delta}）"})
    return out


def run_mode_b() -> list:
    """模式B回归：3份复杂案情 → 维权路线结构化输出正确性"""
    from func_client import FuncClient
    client = FuncClient()
    results = []
    try:
        for spec in B_CASES:
            print(f"[模式B回归] {spec['id']} {spec['desc']} ...", flush=True)
            t0 = time.perf_counter()
            rec = {"case_id": spec["id"], "desc": spec["desc"]}
            try:
                resp = client.post_form("/api/consult", {"case_text": spec["case_text"]})
                rec["http_status"] = resp.status_code
                body = resp.json()
                data = body.get("data") or {}
                guard = body.get("guard") or {}
                # 设计内保守路径：Guard驳回重试耗尽 → 降级为"无结论安全答复"
                # （防幻觉机制正确生效：宁可不出结论，也不输出无法条支撑的确定性判断）
                downgraded = (guard.get("passed") is False
                              and str(data.get("reply", "")).strip()
                              and "guard_rejected" in data)
                if downgraded:
                    rec["checks"] = {"http_200": resp.status_code == 200,
                                     "mode_B": body.get("business_mode") == "B",
                                     "safe_downgrade_reply": True}
                    rec["action_route_names"] = []
                    rec["n_evidence_items"] = 0
                    rec["public_resources"] = []
                    rec["duration_sec"] = round(time.perf_counter() - t0, 1)
                    rec["verdict"] = "WARN"
                    _rej = data.get("guard_rejected") or []
                    _first = str(_rej[0])[:60] if _rej else "-"
                    rec["verdict_note"] = ("Guard驳回重试耗尽→降级安全答复（防幻觉设计内路径，记录供人工复核，"
                                           f"驳回原因示例：{_first}）")
                    print(f"    -> WARN {rec['verdict_note'][:80]}")
                    results.append(rec)
                    continue
                checks = {
                    "http_200": resp.status_code == 200,
                    "mode_B": body.get("business_mode") == "B",
                    "case_summary_nonempty": bool(str(data.get("case_summary_plain", "")).strip()),
                    "evidence_checklist>=1": len(data.get("evidence_checklist") or []) >= 1,
                    "action_route>=3": len(data.get("action_route") or []) >= 3,
                }
                route = data.get("action_route") or []
                steps = [s.get("step") for s in route]
                checks["route_steps_ordered"] = steps == sorted(steps) and all(
                    isinstance(s, int) for s in steps) if steps else False
                checks["route_has_channel"] = all(
                    str(s.get("channel", "")).strip() for s in route) if route else False
                checks["route_materials_present"] = all(
                    s.get("materials") for s in route if s.get("name") in ("仲裁", "诉讼")) if route else False
                publics = " ".join(data.get("public_resources") or [])
                checks["public_resources_mentioned"] = any(
                    k in publics for k in ("12348", "法律援助", "人民调解", "劳动监察"))
                checks["guard_passed"] = bool(guard.get("passed"))
                rec["checks"] = checks
                rec["action_route_names"] = [s.get("name") for s in route]
                rec["n_evidence_items"] = len(data.get("evidence_checklist") or [])
                rec["public_resources"] = [p[:40] for p in (data.get("public_resources") or [])[:4]]
                rec["duration_sec"] = round(time.perf_counter() - t0, 1)
                failed = [k for k, v in checks.items() if not v]
                rec["verdict"] = "PASS" if not failed else "FAIL"
                rec["verdict_note"] = "全部校验通过" if not failed else f"未通过项：{failed}"
                print(f"    -> {rec['verdict']} {rec['verdict_note']} ({rec['duration_sec']}s)")
            except Exception as e:
                rec["verdict"] = "FAIL"
                rec["verdict_note"] = f"{type(e).__name__}: {e}"
                print(f"    -> FAIL {rec['verdict_note']}")
            results.append(rec)
    finally:
        client.close()
    return results


def write_report(eval_res: dict, compare: list, b_results: list, limit: int):
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    summary = eval_res.get("summary") or {}
    payload = {"time": now, "limit": limit,
               "mode_a": eval_res, "baseline_compare": compare, "mode_b": b_results}
    (RESULTS_DIR / "regression_results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [f"# 全量回归测试结果（{now}）", ""]
    if summary:
        lines += ["## 模式A：20份标注合同回归（复用 evaluation/run_eval.py 口径）", "",
                  f"- 结果文件：`evaluation/results/{eval_res.get('file', '-')}`",
                  f"- 合同数：{summary.get('contracts')} ｜ 标注陷阱总数：{summary.get('total_annotated')}",
                  f"| 指标 | 本次 | 基线 | 结论 |", "|---|---|---|---|"]
        base = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))["summary"] if BASELINE_PATH.exists() else {}
        cmp_map = {c["metric"]: c for c in compare}
        for metric, label in [("risk_recall_pct", "风险召回率%"),
                              ("risk_false_positive_pct", "风险误报率%"),
                              ("guard_block_rate_pct", "Guard拦截率%"),
                              ("avg_duration_sec", "平均耗时(秒)")]:
            c = cmp_map.get(metric)
            lines.append(f"| {label} | {summary.get(metric)} | {base.get(metric, '-')} | "
                         f"{(c or {}).get('note', '-')} |")
        lines += ["", "### 分合同明细", "",
                  "| 合同 | 标注陷阱 | 命中 | 漏报 | 报告条款 | 拦截 | 耗时s |", "|---|---|---|---|---|---|---|"]
        for c in eval_res.get("contracts", []):
            lines.append(f"| {c.get('file')} | {c.get('annotated_traps')} | {c.get('trap_hits')} | "
                         f"{','.join(c.get('traps_missed') or []) or '-'} | {c.get('clauses')} | "
                         f"{'⛔' if c.get('blocked') else '-'} | {c.get('duration_sec')} |")
    else:
        lines += [f"## 模式A回归异常：{eval_res.get('error')}"]
    lines += ["", "## 模式B：复杂案情结构化输出回归", ""]
    for r in b_results:
        icon = "✅" if r["verdict"] == "PASS" else "❌"
        lines.append(f"### {icon} {r['case_id']}（{r['desc']}）")
        lines.append(f"- 结论：{r['verdict_note']} ｜ HTTP {r.get('http_status')} ｜ 耗时 {r.get('duration_sec')}s")
        lines.append(f"- 维权路线步骤：{' → '.join(r.get('action_route_names') or [])}")
        lines.append(f"- 证据清单条数：{r.get('n_evidence_items')} ｜ "
                     f"公共资源：{'; '.join(r.get('public_resources') or []) or '-'}")
        lines.append("")
    (RESULTS_DIR / "regression_results.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="模式A只评测前N份（0=全部20份）")
    ap.add_argument("--no-b", action="store_true", help="跳过模式B回归")
    args = ap.parse_args()

    eval_res = run_mode_a(args.limit)
    compare = compare_baseline(eval_res.get("summary") or {})
    for c in compare:
        if c.get("metric") != "_":
            print(f"  [基线对比] {c['metric']}: {c['note']}")
    b_results = [] if args.no_b else run_mode_b()
    write_report(eval_res, compare, b_results, args.limit)

    a_fail = bool(eval_res.get("error"))
    b_fail = any(r["verdict"] != "PASS" for r in b_results)
    degraded = [c["metric"] for c in compare if c.get("degraded")]
    print(f"\n[回归汇总] 模式A：{'OK' if not a_fail else '执行异常'}；"
          f"模式B：{'OK' if not b_fail else '存在FAIL'}；退化指标：{degraded or '无'}")
    print(f"报告：{RESULTS_DIR / 'regression_results.md'}")
    sys.exit(1 if (a_fail or b_fail) else 0)


if __name__ == "__main__":
    main()
