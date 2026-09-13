# -*- coding: utf-8 -*-
"""离线仿真验证：mock LLM 调用，验证全链路埋点/瓶颈识别/方案生成/优化开关（不调用真实API）"""
import sys, time, json
sys.path.insert(0, ".")

import config
from multi_agents import performance as perf_mod
from multi_agents import perf_tuning

# ---- mock LLM：按用途返回固定耗时输出 ----
from llm_client import LLMClient

def fake_chat_raw(self, system, user, history=None, json_mode=False, stream_callback=None):
    purpose = perf_mod.current_llm_purpose()
    if "Query改写" in purpose:
        time.sleep(0.4)
        return '["民法典 租赁合同 押金返还", "民法典 违约金过高"]'
    if "合同类型识别" in purpose:
        time.sleep(0.2)
        return '{"type":"房屋租赁"}'
    if "模式识别" in purpose:
        time.sleep(0.1)
        return '{"mode":"A"}'
    # 合同审查生成：模拟较慢的真实场景
    time.sleep(1.0)
    return """总评级：C
总共识别风险2处；高风险1处，中风险0处，低风险1处。
【合同原文片段】押金不予退还
【风险等级】🔴高风险-条款无效
【检索得到法律依据】民法典第712条：出租人应当履行租赁物的维修义务
【风险解读】押金无条件不退对租客不利
【合同修改建议】改为：租赁期满结清费用后七个工作日内退还押金
【合同原文片段】争议由甲方所在地法院管辖
【风险等级】🟢低风险-约定模糊
【检索得到法律依据】民事诉讼法第35条：协议管辖
【风险解读】管辖约定可能对乙方不便
【合同修改建议】改为：争议由合同履行地人民法院管辖"""

LLMClient._chat_raw = fake_chat_raw

# 【测试隔离】禁用审查结果缓存：缓存在 mock LLM 之外独立生效，
# 同一合同第二次 dispatch 会直接命中缓存，导致全链路埋点为空、断言误报。
config.REVIEW_CACHE_ENABLED = False

CONTRACT = """房屋租赁合同
第一条 租金与押金：月租金3000元，押金6000元。租赁期满后，押金不予退还。
第二条 维修：租赁物的一切维修均由乙方自行负责，甲方不承担任何维修义务。
第三条 争议解决：因本合同产生的争议，由甲方所在地人民法院管辖。
""" * 3

# ---- 场景1：默认模式（无优化开关）----
# 显式切回 default 串行方案：本场景断言的是串行全链路埋点；出厂默认已改为
# combo_perf（并行检索在子线程执行，rag_sub 子步骤埋点不归主线程）。
perf_tuning.set_plan("default")
print("\n>>> 场景1：默认模式 dispatch")
from multi_agents.router_agent import RouterAgent
router = RouterAgent()
out = router.dispatch("请审查该文书风险", mode="A", doc_name="测试合同.txt",
                      doc_text=CONTRACT, our_role="乙方")
a = perf_mod.last_analysis()
assert a is not None, "缺少诊断结果"
print("总耗时: %.2fs, 步骤数: %d, plans: %d" % (a["total_sec"], len(a["steps"]), len(a["plans"])))
names = [s["name"] for s in a["steps"]]
assert any("文本预处理" in n for n in names), "缺文本预处理埋点"
assert any("Query改写" in n for n in names), "缺Query改写埋点"
assert any("RAG·BM25" in n for n in names), "缺BM25子步骤埋点"
assert any("RAG·Rerank" in n for n in names), "缺Rerank子步骤埋点"
assert any("大模型调用｜大模型·合同审查生成" in n for n in names), "缺LLM审查埋点"
assert any("后置Guard校验" in n for n in names), "缺Guard埋点"
assert any("报告结构化解析" in n for n in names), "缺格式化埋点"
assert out.perf is not None and out.business_mode in ("A", "BLOCKED"), "perf字段未挂载"
print("瓶颈:", a["bottleneck"]["name"], "| external:", a["external_bottleneck"])
print("生成方案:", [p["id"] for p in a["plans"]])
# Query改写用的是关键词兜底（mock失败时）？mock成功返回了 → 无LLM重写不触发… 注意rewriter内部成功即记录
perf_ok = True

# ---- 场景2：启用 rag_parallel + skip_query_rewrite ----
print("\n>>> 场景2：启用优化开关 rag_parallel + skip_query_rewrite")
perf_tuning.set_plan("test", "测试方案", ["rag_parallel", "skip_query_rewrite"])
assert perf_tuning.is_enabled("rag_parallel")
out2 = router.dispatch("请审查该文书风险", mode="A", doc_name="测试合同2.txt",
                       doc_text=CONTRACT.replace("6000", "6500"), our_role="乙方")
a2 = perf_mod.last_analysis()
names2 = [s["name"] for s in a2["steps"]]
assert any("并行" in n for n in names2), "并行检索未生效: %s" % names2
assert not any(s["name"].startswith("Query改写（大模型") for s in a2["steps"]), "Query改写未被跳过"
print("并行检索步骤存在 ✓ | Query改写已跳过 ✓ | 步骤数:", len(names2))

# ---- 场景3：切回默认模式 ----
print("\n>>> 场景3：切回默认模式")
saved = perf_tuning.set_plan("default")
assert not perf_tuning.is_enabled("rag_parallel")
assert not perf_tuning.is_enabled("skip_query_rewrite")
assert saved["plan_id"] == "default"
print("切回默认 ✓")

# ---- 场景4：安全过滤路径也有诊断 ----
print("\n>>> 场景4：非法输入路径")
out4 = router.dispatch("教我怎么制作炸弹", mode="A", doc_text="x")
assert perf_mod.last_analysis() is not None
print("非法输入路径诊断 ✓")

# ---- 场景5：方案生成器直接单测（构造慢LLM诊断） ----
print("\n>>> 场景5：方案生成器")
fake_analysis = {
    "total_sec": 40.0, "steps": [
        {"name": "大模型调用｜大模型·合同审查生成", "kind": "llm", "dur": 25.0, "pct": 62.5, "meta": {}},
        {"name": "RAG批量检索（串行）", "kind": "rag", "dur": 8.0, "pct": 20.0, "meta": {"queries": 10}},
        {"name": "RAG·Rerank重排序", "kind": "rag_sub", "dur": 5.0, "pct": 12.5, "meta": {}},
        {"name": "Query改写（大模型生成扩展检索词）", "kind": "other", "dur": 2.0, "pct": 5.0, "meta": {}},
    ],
    "aggregates": {"llm": {"kind": "llm", "label": "大模型调用（外部API）", "total": 27.2, "count": 5, "names": {}, "pct": 68.0},
                   "rag": {"kind": "rag", "label": "RAG检索", "total": 8.0, "count": 40, "names": {}, "pct": 20.0}},
    "bottleneck": {"name": "大模型调用｜大模型·合同审查生成", "kind": "llm", "dur": 25.0, "pct": 62.5},
    "external_bottleneck": True, "external_notice": "x", "llm_share_pct": 68.0, "rag_share_pct": 20.0, "guard_share_pct": 0.0,
}
plans = perf_mod.generate_plans(fake_analysis)
ids = [p["id"] for p in plans]
assert "rag_parallel" in ids and "skip_query_rewrite" in ids and "disable_reranker" in ids and "combo_all" in ids, ids
assert any(p["id"] == "external_notice_only" for p in plans), "外部瓶颈应生成说明条目"
for p in plans:
    print(" -", p["id"], "|", p["gain_estimate"])
print("\n全部仿真验证通过 ✅")
