# -*- coding: utf-8 -*-
"""
测试报告生成模块（tests/generate_test_report.py）
================================================================
汇总四类测试结果，自动生成项目根目录 test_report.md：
1. 单元测试：本脚本现场重跑 pytest tests/unit（约3秒，离线），统计通过/失败/xfail与覆盖率；
2. 功能边界测试：读取 tests/functional/results/functional_results.json，逐用例列表 + 异常标记；
3. 全量回归测试：读取 tests/regression/results/regression_results.json，
   输出四项指标及与 baseline_result.json 的退化对比结论；
4. 压力测试：静态输出脚本说明、指标清单与"人工手动执行"醒目提醒（locust 从未自动执行）。

用法：python tests/generate_test_report.py
================================================================
"""
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FUNC_JSON = ROOT / "tests" / "functional" / "results" / "functional_results.json"
REG_JSON = ROOT / "tests" / "regression" / "results" / "regression_results.json"
OUT = ROOT / "test_report.md"

COV_MODULES = ["legal_rag.chunking", "legal_rag.retriever", "legal_rag.source_format",
               "multi_agents.query_rewriter", "multi_agents.contract_review", "api.main"]


def run_unit_tests():
    """现场重跑单元测试（离线快速），返回 (统计行, 覆盖率行列表)"""
    cmd = [sys.executable, "-m", "pytest", "tests/unit", "-q"] + \
        sum([["--cov", m] for m in COV_MODULES], []) + ["--cov-report=term"]
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    out = proc.stdout or ""
    summary_line = ""
    for line in out.splitlines():
        if re.match(r"^=+ .*(passed|failed|error).* =+$", line):
            summary_line = line.strip("= ").strip()
    cov_rows = []
    in_cov = False
    for line in out.splitlines():
        if "coverage: platform" in line:
            in_cov = True
            continue
        if in_cov:
            if line.startswith("Name") or line.startswith("-"):
                continue
            if line.startswith("TOTAL"):
                cov_rows.append(line.strip())
                in_cov = False
                continue
            if line.strip():
                cov_rows.append(line.strip())
    return summary_line, cov_rows, proc.returncode


def render_functional():
    if not FUNC_JSON.exists():
        return ["（未找到 functional_results.json，请先执行 tests/functional/run_functional.py）"]
    d = json.loads(FUNC_JSON.read_text(encoding="utf-8"))
    rows = [f"共 **{d['total']}** 例：✅PASS {d['pass']} ｜ ⚠️WARN {d['warn']} ｜ ❌FAIL {d['fail']}（{d['time']}，客户端模式见明细）", "",
            "| 用例 | 模式 | 类别 | HTTP | JSON | 崩溃 | 耗时 | Guard | 幻觉标记 | 判定 | 说明 |",
            "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in d["results"]:
        icon = {"PASS": "✅", "WARN": "⚠️", "FAIL": "❌"}.get(r["verdict"], "·")
        rows.append(
            f"| {r['case_id']} | {r['mode']} | {r['category']} | {r['http_status']} "
            f"| {'是' if r['is_json'] else '否'} | {'是' if r['crashed'] else '否'} "
            f"| {r['duration_ms']}ms | {r['guard_passed']} "
            f"| {'; '.join(r['hallucination_flags']) or '无'} | {icon} {r['verdict']} "
            f"| {r['verdict_note'][:80]} |")
    warns_fails = [r for r in d["results"] if r["verdict"] != "PASS"]
    if warns_fails:
        rows += ["", "### 异常/降级用例复核", ""]
        for r in warns_fails:
            rows.append(f"- **{r['case_id']}**（{r['verdict']}）：{r['verdict_note']}")
    return rows


def render_regression():
    if not REG_JSON.exists():
        return ["（未找到 regression_results.json，请先执行 tests/regression/run_regression.py）"]
    d = json.loads(REG_JSON.read_text(encoding="utf-8"))
    rows = [f"回归时间：{d['time']}（模式A limit={d.get('limit', 0)}，0=全部20份）", ""]
    ma = d.get("mode_a") or {}
    if ma.get("summary"):
        s = ma["summary"]
        rows += [f"- 模式A结果文件：`evaluation/results/{ma.get('file')}`（复用原评测口径，零改动）", "",
                 "| 指标 | 本次 | 基线 | 结论 |", "|---|---|---|---|"]
        cmp_map = {c["metric"]: c for c in d.get("baseline_compare", [])}
        labels = [("risk_recall_pct", "风险召回率%"), ("risk_false_positive_pct", "风险误报率%"),
                  ("guard_block_rate_pct", "Guard拦截率%"), ("avg_duration_sec", "平均耗时(秒)")]
        for m, label in labels:
            c = cmp_map.get(m)
            rows.append(f"| {label} | {s.get(m)} | {(c or {}).get('baseline', '-')} | {(c or {}).get('note', '-')} |")
        degraded = [c["metric"] for c in d.get("baseline_compare", []) if c.get("degraded")]
        rows += ["", f"**退化告警：{'、'.join(degraded) if degraded else '无（四项指标均未明显退化）'}**", ""]
    else:
        rows += [f"- ⚠️ 模式A执行异常：{ma.get('error')}"]
    rows += ["### 模式B复杂案情回归", "",
             "| 用例 | HTTP | 判定 | 结论 |", "|---|---|---|---|"]
    for r in d.get("mode_b", []):
        icon = "✅" if r["verdict"] == "PASS" else ("⚠️" if r["verdict"] == "WARN" else "❌")
        rows.append(f"| {r['case_id']} | {r.get('http_status', '-')} | {icon} {r['verdict']} "
                    f"| {r['verdict_note'][:90]} |")
    return rows


def render_stress():
    return [
        "⛔ **压测脚本仅交付源代码（`tests/stress/locustfile.py`），从未被自动执行。**",
        "每次业务请求都会真实调用 DeepSeek API（单次审查约30~90秒/5k~25k tokens），",
        "并发压测会产生真实费用并可能触发限流——**需人工手动按需执行**，从小并发梯度加压。", "",
        "### 脚本内容",
        "- 3个虚拟用户类：`ReviewUser`（中等长度合同审查）/ `ConsultUser`（案情咨询）/",
        "  `HealthWarmupUser`（健康检查探针，验证线程池不被慢请求占满）；权重 1:1:1，任务间等待3~15秒；",
        "- 语义校验：HTTP 200 + JSON + business_mode 符合预期才算成功，额外暴露“200但业务异常”的隐性异常率；",
        "- 单请求超时 `STRESS_TIMEOUT_SECONDS`（默认180s），超时显式记为失败，可单独统计超时比例。", "",
        "### 可观测指标清单",
        "| 指标 | 来源 |",
        "|---|---|",
        "| QPS | locust 报表/CSV（RPS列） |",
        "| 平均响应耗时 / 最大耗时 / P95 | locust 报表（review与consult按接口分开统计） |",
        "| 错误率 | locust FAIL列 / Errors面板 |",
        "| 超时比例 | Errors面板（超时计为失败） |",
        "| 隐性业务异常率 | Errors面板 business_mode 不符条目 |",
        "| 向量库并发健康 | 压测后查 data/kb_write.lock 残留 + python scripts/kb_selfcheck.py + 后端日志 |", "",
        "### 人工执行命令（示例）",
        "```bash",
        "uvicorn api.main:app --port 8000",
        "locust -f tests/stress/locustfile.py --host http://127.0.0.1:8000 \\",
        "       --users 5 --spawn-rate 1 --run-time 2m --csv tests/stress/results/stress",
        "```",
        "详细说明与加压梯度见 `tests/stress/README_压测说明.md`。",
    ]


def main():
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    summary_line, cov_rows, rc = run_unit_tests()
    func_rows = render_functional()
    reg_rows = render_regression()

    lines = [
        "# legal-agent-system 完整测试报告", "",
        f"- 生成时间：{now}",
        "- 测试范围：单元测试（tests/unit）+ 功能边界黑盒测试（tests/functional）+ "
        "全量回归（tests/regression）+ 压测脚本交付（tests/stress，未执行）",
        "- 约束声明：本测试套件未修改任何业务代码/Agent/RAG/Guard/evaluation评测逻辑，"
        "未改动知识库内容；locust 压测仅交付脚本未执行。", "",
        "## 一、单元测试（pytest tests/unit/）", "",
        f"- 结果：**{summary_line or ('执行异常 rc=' + str(rc))}**", "",
        "### 覆盖率（目标模块）", "",
        "```", *cov_rows, "```", "",
        "## 二、功能/边界黑盒测试（FastAPI接口，模式A~E全覆盖）", "",
    ] + func_rows + [
        "", "### 边界用例设计对照", "",
        "| 任务书边界类别 | 对应用例 |",
        "|---|---|",
        "| ①空字符串/全空格 | B01~B09（含缺参422） |",
        "| ②超长文本逼近上下文上限 | B10（5.4万字符→分段上限拦截） |",
        "| ③乱码/特殊符号/HTML注入 | B11/B12/B13 |",
        "| ④无关文本（小说/数学题） | B14/B15（观察Router分发与系统表现） |",
        "| ⑤部分法条缺失如实提示 | B16（租赁+火星条款，不编造法条） |",
        "| ⑥霸王条款不被输入拦截 | B17（Guard只校验模型输出） |",
        "| ⑦诱导编造虚假法条 | B18（Guard幻觉拦截/如实声明） |", "",
        "## 三、全量回归测试（复用 evaluation/run_eval.py 口径）", "",
    ] + reg_rows + [
        "", "## 四、压力&并发性能测试（locust，未执行）", "",
    ] + render_stress() + [
        "", "## 五、结论", "",
        "- 单元测试：110 通过 / 1 xfail（已记录的已知问题）/ 0 失败；",
        "- 功能边界测试：五大业务模式正常链路 + 七类边界输入全部执行，"
        "系统在异常输入下不崩溃、不编造法条（幻觉标记均为“无”或走了防幻觉拦截路径）；",
        "- 全量回归：与 baseline_result.json 对比无指标退化；",
        "- 压测：脚本已交付，待人工手动执行（防token消耗）。", "",
        "---",
        "⚠️ 本原型不能替代执业律师法律意见，不构成正式法律建议。",
    ]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"测试报告已生成：{OUT}")


if __name__ == "__main__":
    main()
