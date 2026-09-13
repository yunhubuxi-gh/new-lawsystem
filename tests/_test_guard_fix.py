# -*- coding: utf-8 -*-
"""离线仿真验证：Guard幻觉校验修复（区分用户合同内容/真幻觉/空池降级），不调用真实LLM"""
import sys
sys.path.insert(0, ".")

import config
from multi_agents import post_guard as pg
from multi_agents.post_guard import PostGuardAgent, sanitize_unverified_clauses
from multi_agents.guard_check_agent import GuardCheckAgent
from legal_rag.schemas import RetrievedEvidence

POOL = [
    RetrievedEvidence(law_name="中华人民共和国民法典", article_no="第四百九十七条", chapter="", text="格式条款无效情形原文……", score=0.9),
    RetrievedEvidence(law_name="中华人民共和国民法典", article_no="第七百一十二条", chapter="", text="出租人应当履行租赁物的维修义务。", score=0.8),
]
agent = PostGuardAgent()

# ---------- 场景1：合同原文片段（含合同自身条款号/霸王条款）不再被判幻觉 ----------
RAW1 = """总评级：C
总共识别风险2处；高风险1处，中风险0处，低风险1处。
【合同原文片段】第三条 押金不予退还，第五条 乙方伤亡甲方概不负责
【风险等级】🔴高风险-条款无效
【检索得到法律依据】格式条款无效情形原文……｜中华人民共和国民法典、第四百九十七条
【风险解读】押金无条件不退属于霸王条款，修改建议改为：第3条修改为结清费用后退还押金
【合同修改建议】改为：租赁期满结清费用后七个工作日内退还押金（即第四条）
【合同原文片段】第七条 维修全部由乙方负责
【风险等级】🟡中风险-显失公平/可调整
【检索得到法律依据】出租人应当履行租赁物的维修义务。｜中华人民共和国民法典、第七百一十二条
【风险解读】免除甲方法定维修义务
【合同修改建议】改为：第七条 正常损耗由甲方负责维修"""
CONTRACT1 = "房屋租赁合同\n第三条 押金不予退还。\n第四条 甲方不承担维修。\n第五条 乙方伤亡甲方概不负责。\n第七条 维修全部由乙方负责。"
r1 = agent.check(RAW1, {"clauses": []}, POOL, contract_text=CONTRACT1)
assert r1.passed, f"场景1失败：{[x.reason for x in r1.rejected]}"
print("场景1 ✓ 合同原文片段/合同条款号/修改建议中的条款号均不再被判幻觉")

# ---------- 场景2：法律依据段引用池外法条 → 软性(unverified)，only_soft=True ----------
RAW2 = RAW1 + "\n【检索得到法律依据】竞业限制条款……｜劳动合同法、第二十三条"
r2 = agent.check(RAW2, {"clauses": []}, POOL, contract_text=CONTRACT1)
assert not r2.passed
assert r2.only_soft, "池外引用应为软性"
assert r2.notice == pg.HALLUCINATION_NOTICE  # 未降级前仍是拦截提示（由Router决定降级）
print("场景2 ✓ 池外法条引用=软性驳回（only_soft），可降级放行")

# ---------- 场景3：篡改RAG原文 → 硬性(fabricate)，不可降级 ----------
report3 = {"clauses": [{"risk_level": "高风险", "evidences": [
    {"law_name": "中华人民共和国民法典", "article_no": "第七百一十二条",
     "text": "出租人无须履行任何维修义务（篡改版）。"}], "risk_interpretation": "x"}]}
r3 = agent.check(RAW1, report3, POOL, contract_text=CONTRACT1)
assert not r3.passed and not r3.only_soft and any(x.severity == "fabricate" for x in r3.rejected)
print("场景3 ✓ 篡改RAG原文=真幻觉硬拦截（only_soft=False，终止能力保留）")

# ---------- 场景4：逻辑冲突 → 硬性(conflict) ----------
report4 = {"clauses": [{"risk_level": "高风险", "evidences": [], "risk_interpretation": "该条款合法有效"}]}
r4 = agent.check(RAW1, report4, POOL, contract_text=CONTRACT1)
assert any(x.severity == "conflict" for x in r4.rejected)
print("场景4 ✓ 逻辑冲突仍硬拦截")

# ---------- 场景5：空池(rag_pool_empty) → 跳过第一层，不终止 ----------
RAW5 = "【检索得到法律依据】随便什么法｜劳动合同法、第九十条\n【风险解读】x"
r5 = agent.check(RAW5, {"clauses": []}, [], contract_text=CONTRACT1, rag_pool_empty=True)
assert r5.passed, f"场景5失败：{[x.reason for x in r5.rejected]}"
print("场景5 ✓ RAG空池：第一层跳过，审查继续")

# ---------- 场景6：降级配套 sanitize_unverified_clauses ----------
from multi_agents.schemas import ContractReviewReport, ClauseRisk, RiskSummary
rep = ContractReviewReport(doc_name="t", our_role="甲方", clauses=[
    ClauseRisk(clause_id="风险1", clause_text="x", risk_level="高风险", risk_interpretation="押金不退有风险")])
n = sanitize_unverified_clauses(rep)
assert n == 1 and "缺少相关法条支撑" in rep.clauses[0].risk_interpretation
# 补声明后应通过Guard覆盖性校验 + 程序通道（空证据池+诚实声明 → rule4放行）
g = GuardCheckAgent()
res = g.check(rep.model_dump(), [], use_llm=False)
assert res.passed, f"场景6失败：{[x.reason for x in res.rejected]}"
print("场景6 ✓ 无证据条目补诚实声明后，覆盖性校验与程序通道放行")

# ---------- 场景7：PARTIAL_LAW_NOTICE 视为诚实声明（rule4放行） ----------
res7 = g.check({"reply": "部分法条未检索到，部分风险仅供参考：该约定应当无效"}, [], use_llm=False)
assert res7.passed, f"场景7失败：{[x.reason for x in res7.rejected_items]}"
print("场景7 ✓ PARTIAL_LAW_NOTICE 纳入诚实声明白名单")

# ---------- 场景8：端到端（mock LLM）：霸王条款合同 + 模型引用池外法条 → 出报告不终止 ----------
print("\n场景8：端到端 mock 审查（霸王条款合同 + 池外引用）")
from llm_client import LLMClient

def fake_chat_raw(self, system, user, history=None, json_mode=False, stream_callback=None):
    if "Query改写" in (pg_current := __import__("multi_agents.performance", fromlist=["x"]).current_llm_purpose()):
        return '["民法典 押金返还", "民法典 格式条款无效"]'
    if "合同类型识别" in pg_current:
        return '{"type":"房屋租赁"}'
    if "模式识别" in pg_current:
        return '{"mode":"A"}'
    return RAW2  # 含池外引用（劳动合同法第二十三条）→ 触发软性驳回路径

LLMClient._chat_raw = fake_chat_raw
from multi_agents.router_agent import RouterAgent
router = RouterAgent()
contract_text = open("test_contracts/01_租房合同_A押金霸王版.txt", encoding="utf-8").read()
out = router.dispatch("请审查该文书风险", mode="A", doc_name="01_租房合同_A押金霸王版.txt",
                      doc_text=contract_text, our_role="乙方")
assert out.business_mode == "A", f"business_mode={out.business_mode}"
assert not out.data.get("review_error"), f"仍被拦截：{out.data.get('review_error')}"
assert out.data.get("clauses"), "无风险条目输出"
warns = out.guard.warnings
print(f"  报告输出 {len(out.data['clauses'])} 条风险 ✓｜警告 {len(warns)} 条")
for w in warns:
    print("   ⚠️", w[:80])

# ---------- 场景9：端到端 RAG空池 → 不终止，出报告+提示 ----------
print("\n场景9：端到端 RAG空池（检索不到任何法条）")
from legal_rag.retriever import get_rag
from legal_rag.schemas import RetrievalResult
rag = get_rag()
orig_search = LegalRAG_search = rag.search
def empty_search(self, query, top_k=None, agent_domain=None):
    return RetrievalResult(query=query, evidences=[],
                           empty_reason="未检索到与该query匹配的法条")
import legal_rag.retriever as retr_mod
retr_mod.LegalRAG.search = empty_search
try:
    out9 = router.dispatch("请审查该文书风险", mode="A", doc_name="合同X.txt",
                           doc_text=contract_text + "（变体触发重新检索）", our_role="乙方")
finally:
    retr_mod.LegalRAG.search = orig_search
assert out9.business_mode == "A" and not out9.data.get("review_error"), \
    f"空池仍被拦截：{out9.data.get('review_error')}"
assert out9.data.get("clauses"), "空池无报告"
joined = str(out9.data)
assert ("部分法条未检索到" in joined) or any("部分法条未检索到" in w for w in out9.guard.warnings), \
    "缺少'部分法条未检索到，部分风险仅供参考'提示"
print("  空池报告输出", len(out9.data["clauses"]), "条风险 ✓｜提示已包含 ✓")

print("\n全部9个场景验证通过 ✅")
