# -*- coding: utf-8 -*-
"""
功能/边界黑盒测试执行器（tests/functional/run_functional.py）
================================================================
用法：
  python tests/functional/run_functional.py            # 执行全部用例（含真实LLM调用，耗时较长）
  python tests/functional/run_functional.py --only B01_review_empty_text,B02_review_whitespace
  python tests/functional/run_functional.py --list     # 仅列出用例
  python tests/functional/run_functional.py --fast     # 只跑不依赖LLM的边界用例（uses_llm=False）

行为：
- 串行执行，逐用例记录：请求入参摘要、HTTP状态码、是否JSON、是否崩溃、耗时、
  business_mode/Guard结果、编造法条幻觉标记、判定（PASS/WARN/FAIL）；
- 结果落盘 tests/functional/results/functional_results.json 与 functional_results.md；
- 单用例失败不中断批次；Ctrl+C 可中断，已完成结果仍然落盘。

判定规则：
- HTTP状态与期望不符、崩溃、非JSON、出现编造法条标记 → FAIL；
- 用例本身运行成功但业务侧走了"拦截/诚实声明"这类设计内保守路径 → WARN；
- 其余 → PASS。
================================================================
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from func_client import FuncClient, CaseResult, summarize_response, timed_post  # noqa: E402
from cases import CASES, make_huge_contract  # noqa: E402

RESULTS_DIR = Path(__file__).resolve().parent / "results"


def run_case(client: FuncClient, spec: dict) -> CaseResult:
    data = dict(spec["data"])
    if data.get("text") == "__HUGE__":
        data["text"] = make_huge_contract()
    req_summary = json.dumps(
        {k: (v[:120] + f"…(共{len(v)}字符)" if isinstance(v, str) and len(v) > 120 else v)
         for k, v in data.items()}, ensure_ascii=False)
    cr = CaseResult(case_id=spec["id"], endpoint=spec["endpoint"], mode=spec["mode"],
                    category=spec["category"], request_summary=req_summary)
    resp = timed_post(client, cr, spec["endpoint"], data)
    if resp is None:
        cr.verdict = "FAIL"
        cr.verdict_note = f"请求层崩溃：{cr.error_text}"
        return cr
    body = summarize_response(cr, resp)
    expect = spec["expect_status"]
    status_ok = (cr.http_status == expect) if isinstance(expect, int) else (cr.http_status in expect)
    if not cr.is_json:
        cr.verdict = "FAIL"
        cr.verdict_note = f"HTTP {cr.http_status} 且响应非JSON"
        return cr
    # FastAPI 参数校验拒绝（422 + detail）：防呆设计内路径，直接PASS，不走业务校验
    if cr.http_status == 422 and body.get("detail"):
        cr.verdict = "PASS" if status_ok else "FAIL"
        cr.verdict_note = "FastAPI入参校验拒绝（422 detail），未进入业务链路"
        return cr
    try:
        ok, note = spec["validate"](body, cr)
    except Exception as e:
        ok, note = False, f"校验函数异常：{type(e).__name__}: {e}"
    notes = [note or ""]
    # 设计内保守路径（拦截/诚实声明）降级为 WARN
    conservative = (cr.business_mode == "BLOCKED") or \
                   (cr.guard_passed is False) or \
                   ("未检索到" in cr.guard_message) or cr.extra.get("law_shortage_notice")
    if not status_ok:
        cr.verdict = "FAIL"
        notes.append(f"HTTP状态{cr.http_status}，期望{expect}")
    elif cr.hallucination_flags:
        cr.verdict = "FAIL"
        notes.extend(cr.hallucination_flags)
    elif not ok:
        cr.verdict = "FAIL"
        notes.append("业务校验未通过")
    elif conservative:
        cr.verdict = "WARN"
        notes.append("走了拦截/诚实声明等设计内保守路径（记录供复核）")
    else:
        cr.verdict = "PASS"
    cr.verdict_note = "；".join(n for n in notes if n)[:400]
    return cr


def write_reports(results):
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    payload = {"time": now,
               "total": len(results),
               "pass": sum(1 for r in results if r.verdict == "PASS"),
               "warn": sum(1 for r in results if r.verdict == "WARN"),
               "fail": sum(1 for r in results if r.verdict == "FAIL"),
               "results": [r.to_dict() for r in results]}
    (RESULTS_DIR / "functional_results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [f"# 功能/边界黑盒测试结果（{now}）", "",
             f"共 {payload['total']} 例：✅PASS {payload['pass']} ｜ ⚠️WARN {payload['warn']} ｜ ❌FAIL {payload['fail']}",
             ""]
    for r in results:
        icon = {"PASS": "✅", "WARN": "⚠️", "FAIL": "❌"}.get(r.verdict, "·")
        lines.append(f"## {icon} {r.case_id}（模式{r.mode}·{r.category}）{r.verdict}")
        lines.append(f"- 接口：`POST {r.endpoint}` ｜ HTTP {r.http_status} ｜ "
                     f"JSON={'是' if r.is_json else '否'} ｜ 崩溃={'是' if r.crashed else '否'} ｜ 耗时 {r.duration_ms}ms")
        lines.append(f"- 请求摘要：{r.request_summary[:200]}")
        lines.append(f"- business_mode={r.business_mode or '-'} ｜ guard_passed={r.guard_passed} "
                     f"｜ 幻觉标记：{'; '.join(r.hallucination_flags) or '无'}")
        lines.append(f"- 结论：{r.verdict_note}")
        lines.append("")
    (RESULTS_DIR / "functional_results.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="只执行指定用例id（逗号分隔）")
    ap.add_argument("--list", action="store_true", help="仅列出用例")
    ap.add_argument("--fast", action="store_true", help="只跑不依赖LLM的用例（uses_llm=False）")
    args = ap.parse_args()

    specs = CASES
    if args.list:
        for s in specs:
            print(f"{s['id']:<38} 模式{s['mode']} {s['category']:<8} llm={'是' if s['uses_llm'] else '否'} {s['desc']}")
        return
    if args.only:
        ids = [x.strip() for x in args.only.split(",") if x.strip()]
        specs = [s for s in specs if s["id"] in ids]
        missing = set(ids) - {s["id"] for s in specs}
        if missing:
            print(f"未知用例id：{missing}")
            sys.exit(2)
    if args.fast:
        specs = [s for s in specs if not s["uses_llm"]]

    client = FuncClient()
    print(f"[功能测试] 客户端模式={client.mode}（{client.base}），用例数={len(specs)}")
    results = []
    try:
        for i, spec in enumerate(specs, 1):
            print(f"[{i}/{len(specs)}] {spec['id']} {spec['desc']} ...", flush=True)
            cr = run_case(client, spec)
            results.append(cr)
            print(f"    -> {cr.verdict} HTTP={cr.http_status} {cr.duration_ms}ms "
                  f"guard={cr.guard_passed} {cr.verdict_note[:120]}", flush=True)
    except KeyboardInterrupt:
        print("\n[中断] 已完成部分结果仍会落盘")
    finally:
        client.close()
        write_reports(results)
    n_pass = sum(1 for r in results if r.verdict == "PASS")
    n_warn = sum(1 for r in results if r.verdict == "WARN")
    n_fail = sum(1 for r in results if r.verdict == "FAIL")
    print(f"\n汇总：PASS {n_pass} / WARN {n_warn} / FAIL {n_fail}（共{len(results)}）")
    print(f"结果文件：{RESULTS_DIR / 'functional_results.md'}")
    sys.exit(1 if n_fail else 0)


if __name__ == "__main__":
    main()
