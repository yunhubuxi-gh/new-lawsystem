# -*- coding: utf-8 -*-
"""
一键回归测试入口（P1-3）
================================================================
按顺序串联执行：
  1. scripts/_test_perf_offline.py   全链路耗时埋点/瓶颈识别/优化开关（mock LLM，不耗token）
  2. scripts/_test_guard_fix.py      Guard幻觉校验修复回归（mock LLM，不耗token）
  3. evaluation/run_eval.py          全量合同审查量化评测（真实LLM，约15-20分钟）

用法：
    python scripts/run_all_tests.py                 # 全部执行
    python scripts/run_all_tests.py --skip-eval     # 只跑两个离线回归（快速冒烟）
    python scripts/run_all_tests.py --save-baseline # 评测结果同时固化为基线锚点

任一环节失败即标记失败并继续/终止（评测失败不阻塞离线项结论），
最后输出汇总报告：每项 PASS/FAIL 与失败摘要。
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable

TASKS = [
    ("耗时埋点/优化开关回归", [str(ROOT / "tests" / "_test_perf_offline.py")]),
    ("Guard幻觉校验回归", [str(ROOT / "tests" / "_test_guard_fix.py")]),
]


def run_step(name: str, cmd: list) -> tuple:
    print(f"\n{'=' * 74}\n▶ [{name}] 开始：{' '.join(cmd)}\n{'-' * 74}", flush=True)
    t0 = time.time()
    proc = subprocess.run([PY, "-B", *cmd], cwd=str(ROOT))
    dur = time.time() - t0
    ok = proc.returncode == 0
    print(f"{'-' * 74}\n{'✅' if ok else '❌'} [{name}] {'通过' if ok else '失败'}"
          f"（退出码{proc.returncode}，耗时{dur:.0f}s）", flush=True)
    return ok, dur


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-eval", action="store_true", help="跳过全量评测（快速冒烟）")
    ap.add_argument("--save-baseline", action="store_true", help="评测结果固化为基线锚点")
    args = ap.parse_args()

    print("🧪 项目回归测试套件（P1-3 一键执行）")
    results = []
    for name, cmd in TASKS:
        results.append((name, *run_step(name, cmd)))

    if not args.skip_eval:
        eval_cmd = ["evaluation/run_eval.py"]
        if args.save_baseline:
            eval_cmd.append("--save-baseline")
        results.append(("全量量化评测（真实LLM）", *run_step("全量量化评测（真实LLM，约15-20分钟）", eval_cmd)))
    else:
        print("\n⏭️ 已按参数跳过全量评测（--skip-eval）")

    # ---------- 汇总 ----------
    print(f"\n{'=' * 74}\n📋 回归测试汇总报告\n{'-' * 74}")
    n_pass = sum(1 for _, ok, _ in results if ok)
    for name, ok, dur in results:
        print(f"  {'✅ PASS' if ok else '❌ FAIL'}  {name}（{dur:.0f}s）")
    print(f"{'-' * 74}")
    print(f"  合计：{n_pass}/{len(results)} 项通过", "—— 全部通过 ✅" if n_pass == len(results)
          else "—— 存在失败项，请根据上方日志排查 ❌")
    print(f"{'=' * 74}")
    return 0 if n_pass == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
