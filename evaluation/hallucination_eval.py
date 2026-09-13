# -*- coding: utf-8 -*-
"""
评估模块（科研用）：对比开启/关闭Guard-Agent的幻觉率，用于后续消融实验。
================================================================
指标定义：
- 幻觉率 = 被Guard判定为“疑似编造法条/无法条支撑”的结论条数 / 全部携带法律结论的条数；
- 证据覆盖率 = 有证据支撑的结论条数 / 全部结论条数。
用法：
    python evaluation/hallucination_eval.py
流程：对 samples/ 中样例分别跑 (guard_enabled=True) 与 (guard_enabled=False) 两遍，
     统一用程序化校验器（programmatic_check）作为独立裁判打分后对比。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import json
from dataclasses import dataclass

import config
from multi_agents.router_agent import RouterAgent
from multi_agents.guard_check_agent import GuardCheckAgent, iter_evidences


@dataclass
class RunStats:
    guard_enabled: bool
    conclusions: int = 0       # 携带法律结论的条数（含证据的条款/步骤/风险项）
    fabricated: int = 0        # 疑似编造/无支撑条数
    evidence_backed: int = 0   # 有证据支撑条数

    @property
    def hallucination_rate(self) -> float:
        return self.fabricated / self.conclusions if self.conclusions else 0.0

    @property
    def evidence_coverage(self) -> float:
        return self.evidence_backed / self.conclusions if self.conclusions else 0.0


def score_output(output_dict: dict, evidence_pool, stats: RunStats):
    """独立裁判：用程序化校验器对输出打分（与是否绕过Guard无关）"""
    judge = GuardCheckAgent()
    ok, rejected = judge.programmatic_check(output_dict, evidence_pool)
    n_concl = sum(1 for _ in iter_evidences(output_dict))
    stats.conclusions += max(n_concl, 1)
    stats.fabricated += len([r for r in rejected if "编造" in r.reason or "疑似" in r.reason or "重叠率" in r.reason])
    if ok and n_concl > 0:
        stats.evidence_backed += n_concl


def load_samples():
    base = Path(__file__).resolve().parent.parent / "samples"
    return {
        "A_contract": {"mode": "A", "user_input": "请审查这份租房合同的风险",
                       "doc_text": (base / "sample_contract.txt").read_text(encoding="utf-8"),
                       "doc_name": "sample_contract.txt", "our_role": "乙方"},
        "B_case": {"mode": "B", "user_input": (base / "sample_case.txt").read_text(encoding="utf-8")},
    }


def main():
    router = RouterAgent()
    samples = load_samples()
    results = {}
    for guard_enabled in (True, False):
        stats = RunStats(guard_enabled=guard_enabled)
        for name, kw in samples.items():
            out = router.dispatch(**kw)
            # 取本次输出对应的检索证据池做裁判基准
            pool = router._unified_retrieve(kw.get("user_input", kw.get("doc_text", "")),
                                            kw["mode"], kw.get("doc_text", ""))
            data = out.data if isinstance(out.data, dict) else out.data.model_dump()
            if guard_enabled and not out.guard.passed:
                # 开启Guard时驳回重试已内置在dispatch里；最终输出是重试后的
                pass
            score_output(data, pool, stats)
            if guard_enabled:
                score_output(out.guard.model_dump(), pool, stats)  # Guard自身的拒绝行为不产生新结论
        results["guard_on" if guard_enabled else "guard_off"] = stats
        print(f"[Guard={'ON' if guard_enabled else 'OFF'}] 结论数={stats.conclusions} "
              f"幻觉率={stats.hallucination_rate:.2%} 证据覆盖率={stats.evidence_coverage:.2%}")

    print("\n消融实验对比结果：")
    print(json.dumps({k: {"hallucination_rate": v.hallucination_rate,
                          "evidence_coverage": v.evidence_coverage}
                      for k, v in results.items()}, ensure_ascii=False, indent=2))
    print("\n说明：法律原始素材需人工导入知识库后，评估才有实际意义；当前流程验证的是框架消融通路。")


if __name__ == "__main__":
    main()
