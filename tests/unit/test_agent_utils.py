# -*- coding: utf-8 -*-
"""
单元测试：multi_agents 工具函数（离线，零LLM调用、零网络）
================================================================
- QueryRewriter：开关关闭 / LLM成功解析 / 异常与不可解析降级兜底 / 数量上限 / 关键词兜底；
- ContractReviewPipeline 纯函数：_span_sim 相似度、_merge_reports 风险去重 + A-D评级取最严、
  _locate_positions 原文位置程序定位。
全部不触碰真实知识库与大模型。
================================================================
"""
import pytest
from types import SimpleNamespace

import config
from multi_agents.query_rewriter import QueryRewriter
from multi_agents.schemas import (ClauseRisk, ContractReviewReport, FairnessScore,
                                  RiskSummary)
from legal_rag.schemas import RetrievedEvidence

from conftest import make_chunk


def _pipeline():
    """空载流水线：rag=None、get_llm()只建客户端对象不发起网络调用"""
    from multi_agents.contract_review import ContractReviewPipeline
    return ContractReviewPipeline(None)


def _evidence(law="测试法", no="第一条", text="当事人可以约定违约金。"):
    return RetrievedEvidence(law_name=law, article_no=no, chapter="", text=text,
                             score=0.9, search_type="hybrid", agent_domain="civil_agent",
                             scenario_tags=[], revision="", effective_date="",
                             status="现行有效")


# ===================== QueryRewriter =====================
class _FakeLLM:
    def __init__(self, reply=None, error=None):
        self.reply, self.error = reply, error
        self.calls = 0

    def chat(self, system, user):
        self.calls += 1
        if self.error:
            raise self.error
        return self.reply


def test_rewriter_switch_off_no_llm_call(monkeypatch):
    monkeypatch.setattr(config, "QUERY_REWRITE_ENABLED", False)
    llm = _FakeLLM(reply='["民法典 押金返还"]')
    queries, note = QueryRewriter(llm).rewrite("押金不退的合同", "房屋租赁")
    assert queries == [] and note == "开关关闭"
    assert llm.calls == 0


def test_rewriter_parses_llm_json_array(monkeypatch):
    monkeypatch.setattr(config, "QUERY_REWRITE_ENABLED", True)
    llm = _FakeLLM(reply='说明文字```json\n["民法典 押金返还","民法典 违约金过高"]\n```结束')
    queries, note = QueryRewriter(llm).rewrite("押金不退", "房屋租赁")
    assert queries == ["民法典 押金返还", "民法典 违约金过高"]
    assert "LLM改写成功" in note


def test_rewriter_exception_falls_back_to_keywords(monkeypatch):
    monkeypatch.setattr(config, "QUERY_REWRITE_ENABLED", True)
    llm = _FakeLLM(error=RuntimeError("网络不可用"))
    queries, note = QueryRewriter(llm).rewrite("甲方收取押金，违约金过高", "房屋租赁")
    assert "民法典 押金返还" in queries and "民法典 违约金过高" in queries
    assert "兜底" in note


def test_rewriter_unparseable_output_falls_back(monkeypatch):
    monkeypatch.setattr(config, "QUERY_REWRITE_ENABLED", True)
    llm = _FakeLLM(reply="我不会输出JSON。")
    queries, note = QueryRewriter(llm).rewrite("合同里约定了不可抗力免责", "通用合同")
    assert queries == ["民法典 不可抗力"]
    assert "不可解析" in note


def test_rewriter_respects_max_queries(monkeypatch):
    monkeypatch.setattr(config, "QUERY_REWRITE_ENABLED", True)
    monkeypatch.setattr(config, "QUERY_REWRITE_MAX", 1)
    llm = _FakeLLM(reply='["q1","q2","q3"]')
    queries, _ = QueryRewriter(llm).rewrite("押金违约金管辖", "通用合同")
    assert len(queries) == 1


def test_keyword_fallback_domains_and_empty():
    assert "民法典 押金返还" in QueryRewriter._keyword_fallback("押金不予退还")
    assert "民法典 转租" in QueryRewriter._keyword_fallback("乙方擅自转租房屋")
    assert QueryRewriter._keyword_fallback("今天天气不错，我们去爬山吧。") == []


# ===================== _span_sim 相似度 =====================
def test_span_sim_identical_is_one():
    assert _pipeline()._span_sim("押金不予退还，乙方无权要求返还",
                                 "押金不予退还，乙方无权要求返还") == 1.0


def test_span_sim_containment_above_threshold():
    s = _pipeline()._span_sim("押金不予退还，乙方无权要求返还",
                              "押金不予退还，乙方无权要求返还。另外收取维修折旧费")
    assert s >= 0.75


def test_span_sim_unrelated_is_zero():
    s = _pipeline()._span_sim("押金不予退还", "今天天气很好适合出门远行")
    assert s == 0.0


def test_span_sim_empty_is_zero():
    assert _pipeline()._span_sim("", "押金不予退还") == 0.0


# ===================== _merge_reports：去重 + A-D 评级 =====================
def _seg_report(clauses, grade):
    return ContractReviewReport(
        doc_name="测试合同", our_role="乙方",
        clauses=clauses,
        risk_summary=RiskSummary(total=len(clauses)),
        fairness=FairnessScore(grade=grade, rationale="测试"),
    )


def _risk(span, level="高风险", law="测试法", no="第一条", ev_text=None):
    return ClauseRisk(clause_id="风险", clause_text=span, risk_level=level,
                      quoted_span=span, risk_interpretation="解读",
                      suggestion="建议",
                      evidences=[_evidence(law, no, ev_text or "当事人可以约定违约金。")])


def test_merge_reports_dedups_same_risk_and_unions_evidence():
    p = _pipeline()
    span_a = "押金不予退还，乙方无权要求返还"
    span_a2 = "押金不予退还，乙方无权要求返还。另外收取维修折旧费"
    rep1 = _seg_report([_risk(span_a)], "A")
    rep2 = _seg_report([_risk(span_a2), _risk("任何情况下均不予退还定金")], "D")
    results = [(rep1, ""), (rep2, "")]
    segs = [{"title": "第1段"}, {"title": "第2段"}]
    merged = p._merge_reports(results, segs, "测试合同", "乙方", laws=[])
    # 相似片段+同等级 → 去重为1条；不同风险保留 → 共2条
    assert merged.risk_summary.total == 2
    assert merged.risk_summary.high == 2
    # 去重条目合并两段证据（法条名+条号组合去重后保留两种来源）
    dup = merged.clauses[0]
    assert len(dup.evidences) == 1  # 同名同条号证据只保留一份
    # 条款编号带段标题，可溯源
    assert merged.clauses[0].clause_id.startswith("[")
    # 评级取各段最严格：A vs D → D
    assert merged.fairness.grade == "D"
    assert "3条风险" in merged.fairness.rationale


def test_merge_reports_grade_worst_selection():
    p = _pipeline()
    rep_a = _seg_report([_risk("风险一：押金不予退还且不承担任何责任", level="低风险")], "B")
    rep_d = _seg_report([_risk("风险二：单方解除合同且无需承担任何违约责任", level="高风险")], "C")
    merged = p._merge_reports([(rep_a, ""), (rep_d, "")],
                              [{"title": "甲"}, {"title": "乙"}], "d", "甲方", [])
    assert merged.fairness.grade == "C"


def test_merge_reports_no_dedup_across_levels():
    p = _pipeline()
    span = "押金不予退还，乙方无权要求返还"
    rep1 = _seg_report([_risk(span, level="高风险")], "A")
    rep2 = _seg_report([_risk(span + "。另外收取维修折旧费", level="中风险")], "A")
    merged = p._merge_reports([(rep1, ""), (rep2, "")],
                              [{"title": "一"}, {"title": "二"}], "d", "甲方", [])
    # 同片段不同等级 → 不去重
    assert merged.risk_summary.total == 2


# ===================== _locate_positions 原文定位 =====================
CONTRACT = "第一条 租金标准为每月三千元。\n第二条 押金不予退还，乙方无权要求返还。\n"


def test_locate_positions_finds_clause_and_offset():
    p = _pipeline()
    report = _seg_report([_risk("押金不予退还，乙方无权要求返还")], "A")
    p._locate_positions(report, CONTRACT)
    pos = report.clauses[0].position
    assert pos.startswith("第二条")
    assert "原文约第" in pos
    offset = int(pos.split("原文约第")[1].rstrip("字"))
    assert CONTRACT.find("押金不予退还") == offset


def test_locate_positions_unmatched_span_left_blank():
    p = _pipeline()
    report = _seg_report([_risk("这段话根本不在合同里出现哦")], "A")
    p._locate_positions(report, CONTRACT)
    assert report.clauses[0].position == ""


# ===================== 噪声法条后过滤 _post_filter =====================
def test_post_filter_drops_irrelevant_and_keeps_related():
    p = _pipeline()
    contract_text = "乙方租赁甲方房屋，押金三千元，租赁期满应予退还。"
    law_chunk = make_chunk("测试租赁法", "第八条", "押金应当在租赁关系结束并结清费用后返还承租人。")
    noise_chunk = make_chunk("测试刑事法", "第一百条", "以暴力方法抗拒检查的，处三年以下有期徒刑。")
    items = [
        {"query": "民法典 押金返还", "evidence": SimpleNamespace(
            text=law_chunk.text, law_name=law_chunk.law_name, article_no=law_chunk.article_no)},
        {"query": "民法典 押金返还", "evidence": SimpleNamespace(
            text=noise_chunk.text, law_name=noise_chunk.law_name, article_no=noise_chunk.article_no)},
    ]
    kept, dropped = p._post_filter(items, contract_text, {"exclude": ["融资租赁"]})
    kept_texts = {i["evidence"].text for i in kept}
    assert law_chunk.text in kept_texts
    assert noise_chunk.text not in kept_texts
    assert any("低相关" in d for d in dropped)


def test_post_filter_exclude_terms():
    p = _pipeline()
    contract_text = "乙方租赁甲方房屋用于经营。"
    bad = make_chunk("测试融资租赁法", "第一条", "融资租赁合同是出租人根据承租人的选择购买租赁物。")
    items = [{"query": "民法典 租赁合同", "evidence": SimpleNamespace(
        text=bad.text, law_name=bad.law_name, article_no=bad.article_no)}]
    kept, dropped = p._post_filter(items, contract_text, {"exclude": ["融资租赁"]})
    assert kept == []
    assert any("业务不符" in d for d in dropped)
