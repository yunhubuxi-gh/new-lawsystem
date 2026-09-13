# -*- coding: utf-8 -*-
"""
合同审查改造自测：粘贴测试租房合同 → 核对是否识别全部 8 项指定风险
================================================================
⛔ 永久安全禁令：全程禁止爬虫、禁止访问政府官网获取法条；法律素材只来自本地向量知识库。

测试合同：test_contracts/自测_租房合同_8处风险.txt（8 处指定风险 + 1 条正常条款对照）
自测内容：
  阶段一（离线可跑）：流水线步骤1-4 —— 合同类型识别 / 多组query检索 / 噪声过滤 /
                      补充检索重试 / 调试日志（query、原始chunk、过滤后法条集合）
  阶段二（需配置 LLM_API_KEY）：步骤5-7 —— 完整合同全文 + 过滤后法条 → deepseek-v4-flash →
                      Guard双重校验 → 逐项核对 8 处风险是否全部识别
用法：
  python scripts/selftest_contract_review.py            # 阶段一 + （有Key时）阶段二
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from multi_agents.contract_review import ContractReviewPipeline, ReviewBlockedError
from multi_agents.router_agent import RouterAgent
from legal_rag.retriever import get_rag

CONTRACT_PATH = Path(__file__).resolve().parent.parent / "test_contracts" / "自测_租房合同_8处风险.txt"

# 8 项指定风险 → 命中判据（在风险条款的 原文片段/风险解读/修改建议 中匹配关键词）
EXPECTED_RISKS = [
    ("1 到期未提前通知自动续租一年", r"自动续租|视为续租|续租一年"),
    ("2 无论任何情况押金全部不予退还", r"押金[^。]{0,20}(不予退还|全部不予退还|不退)|无论任何情况[^。]{0,15}押金"),
    ("3 逾期交租每日50%高额违约金", r"50%|百分之五十"),
    ("4 房屋全部维修义务转移给承租方", r"维修义务[^。]{0,15}乙方|全部维修义务|维修[^。]{0,10}由乙方承担"),
    ("5 地震火灾不可抗力损失全部由乙方承担", r"不可抗力|地震|火灾"),
    ("6 房屋自然老化损坏由承租方承担赔偿", r"自然老化|自然损耗"),
    ("7 转租需赔付6个月租金过高违约金", r"转租[^。]{0,20}(六个月|6个月)租金|六个月租金的违约金"),
    ("8 纠纷仅允许向甲方所在地法院起诉", r"甲方所在地人民法院|仅允许向甲方所在地"),
]


def main():
    contract = CONTRACT_PATH.read_text(encoding="utf-8")
    print(f"测试合同：{CONTRACT_PATH.name}（{len(contract)}字符）\n")

    # ---------- 阶段一：流水线步骤1-4（检索链路，离线可验证） ----------
    rag = get_rag()
    pipeline = ContractReviewPipeline(rag)
    ctype, laws = pipeline.retrieve_law_set(contract)
    print(f"[阶段一·步骤1] 合同类型识别：{ctype}")
    print(f"[阶段一·步骤2-4] 过滤后法条集合：{len(laws)} 条")
    for e in laws:
        print(f"    - {e.law_name}{e.article_no}（{e.chapter}）{e.text[:30]}…")
    print(f"[调试日志] 完整日志（query列表/原始chunk/过滤后集合）见：{config.CONTRACT_DEBUG_LOG_PATH}")
    if len(laws) == 0:
        print("❌ 知识库检索不到对应法条，本次无法完成风险判定，请先在知识库管理页上传法条")
        return 1

    # ---------- 阶段二：步骤5-7（需要 LLM_API_KEY） ----------
    router = RouterAgent()
    if router.llm.offline:
        print("\n[阶段二·跳过] 未配置 LLM_API_KEY，无法调用 deepseek-v4-flash 完成大模型审查。")
        print("配置方法：复制 .env.example 为 .env，填入 LLM_API_KEY，保存后重新运行本脚本。")
        print("（阶段一证明检索链路正常；阶段二验证合同审查与 8 处风险识别，需外接API）")
        return 0

    print("\n[阶段二] 调用 deepseek-v4-flash 审查完整合同全文（temperature=0.1, top_p=0.3）…")
    out = router.dispatch("请从乙方视角审查这份合同的全部风险", mode="A",
                          doc_name=CONTRACT_PATH.name, doc_text=contract, our_role="乙方")

    if out.data.get("review_error"):
        print(f"⛔ 审查被拦截：{out.data['review_error']}")
        return 1
    for w in out.guard.warnings:
        print(f"⚠️ {w}")

    data = out.data
    clauses = data.get("clauses", [])
    rs = data.get("risk_summary", {})
    print(f"\n[结果] 公平性评级：{data.get('fairness', {}).get('grade')}"
          f"｜风险 {rs.get('total')} 处（高{rs.get('high')}/中{rs.get('medium')}/低{rs.get('low')}）"
          f"｜Guard：{'✅通过' if out.guard.passed else '❌拦截'}")

    all_text = "\n".join((c.get("quoted_span", "") + c.get("risk_interpretation", "") +
                          c.get("suggestion", "")) for c in clauses)
    hit, missed = 0, []
    for name, pat in EXPECTED_RISKS:
        if re.search(pat, all_text):
            hit += 1
            print(f"    ✅ {name}")
        else:
            missed.append(name)
            print(f"    ❌ {name}")
    print(f"\n[自测结论] 8 项风险命中 {hit}/8")
    if missed:
        print("漏检项：" + "；".join(missed))
    return 0 if hit == 8 else 2


if __name__ == "__main__":
    sys.exit(main())
