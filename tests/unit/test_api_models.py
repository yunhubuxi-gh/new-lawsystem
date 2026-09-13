# -*- coding: utf-8 -*-
"""
单元测试：api 接口层入参校验（离线，不触发任何 Agent/LLM/RAG 业务链路）
================================================================
- Pydantic 结构化输出模型：非法枚举/缺必填字段 → ValidationError；
- FastAPI 入参模型校验：缺必填表单字段 → 422，空文本 → 400（业务前置校验）；
- /api/health 注入stub知识库（不加载真实1260条知识库与嵌入模型）；
- /api/draft/export 纯本地docx生成（python-docx，零网络）。
注意：TestClient 不进入 lifespan（避免启动时预加载真实知识库）。
================================================================
"""
import io

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import api.main as api_main
from api.main import app
from multi_agents.schemas import (ClauseRisk, ContractReviewReport, FairnessScore,
                                  FinalOutput, GuardCheckResult, ComplianceReport)

from conftest import make_chunk


@pytest.fixture()
def client():
    # 不用 with（不触发 lifespan 预加载）；请求级校验不经过业务链路
    return TestClient(app)


@pytest.fixture()
def stub_rag(monkeypatch):
    """把 legal_rag.retriever.get_rag 替换为stub，/api/health 不加载真实知识库"""
    import legal_rag.retriever as retr
    stub = SimpleNamespaceRag()
    monkeypatch.setattr(retr, "get_rag", lambda: stub)
    monkeypatch.setattr(retr, "_global_rag", stub, raising=False)
    return stub


class SimpleNamespaceRag:
    chunks = []
    vector_backend = lambda self: "unit-test-stub"  # noqa: E731


# ---------- Pydantic 结构化输出模型 ----------
def test_clause_risk_rejects_invalid_risk_level():
    with pytest.raises(ValidationError):
        ClauseRisk(clause_id="风险1", clause_text="条款", risk_level="特大风险")


def test_fairness_score_rejects_grade_out_of_abcd():
    with pytest.raises(ValidationError):
        FairnessScore(grade="E", rationale="不存在的一档")


def test_contract_review_report_requires_doc_name():
    with pytest.raises(ValidationError):
        ContractReviewReport(our_role="甲方")


def test_final_output_requires_data_and_guard():
    with pytest.raises(ValidationError):
        FinalOutput(business_mode="A", disclaimer="x")  # 缺 data / guard
    ok = FinalOutput(business_mode="A", data={}, guard=GuardCheckResult(passed=True),
                     disclaimer="x")
    assert ok.guard.passed and ok.perf is None


def test_compliance_report_subject_type_enum():
    with pytest.raises(ValidationError):
        ComplianceReport(subject_type="government")
    assert ComplianceReport(subject_type="enterprise").subject_type == "enterprise"


# ---------- FastAPI 入参校验：缺必填字段 → 422 ----------
def test_consult_missing_case_text_422(client):
    resp = client.post("/api/consult", data={})
    assert resp.status_code == 422


def test_draft_missing_facts_422(client):
    resp = client.post("/api/draft", data={"doc_type": "借条"})
    assert resp.status_code == 422


def test_qa_missing_question_422(client):
    resp = client.post("/api/qa", data={})
    assert resp.status_code == 422


def test_compliance_missing_scenario_422(client):
    resp = client.post("/api/compliance", data={})
    assert resp.status_code == 422


def test_review_fragment_missing_fragment_422(client):
    resp = client.post("/api/review/fragment", data={})
    assert resp.status_code == 422


def test_review_batch_missing_files_422(client):
    resp = client.post("/api/review/batch", data={})
    assert resp.status_code == 422


# ---------- /api/review 空文本前置校验 → 400（不进入Agent链路） ----------
@pytest.mark.parametrize("payload", [
    {},                                   # 什么都不传
    {"text": ""},                         # 空字符串
    {"text": "    "},                     # 全空格
    {"text": "\n\r\t"},                   # 纯空白控制字符
])
def test_review_empty_text_rejected_400(client, payload):
    resp = client.post("/api/review", data=payload)
    assert resp.status_code == 400
    body = resp.json()
    assert "文书" in body.get("detail", "")


# ---------- /api/health（stub知识库） ----------
def test_health_ok(client, stub_rag):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["knowledge_base_chunks"] == 0
    assert isinstance(body["llm_offline"], bool)
    assert body["disclaimer"]


# ---------- /api/draft/export 纯本地docx导出 ----------
def test_draft_export_docx(client):
    # HTTP响应头为 latin-1 编码：标题需用 ASCII（中文标题的编码限制见下一条已知问题）
    resp = client.post("/api/draft/export", data={"title": "complaint", "body": "原告：张三\n被告：李四"})
    assert resp.status_code == 200
    assert "wordprocessingml" in resp.headers.get("content-type", "")
    content = resp.content
    assert content[:2] == b"PK"  # docx 即 zip 包
    assert len(content) > 200


@pytest.mark.xfail(reason="已知问题（仅记录，不属本测试任务修复范围）：HTTP响应头为latin-1编码，"
                          "中文标题的 Content-Disposition 触发 UnicodeEncodeError；"
                          "Streamlit前端走进程内调用不受影响", strict=False)
def test_draft_export_chinese_title_known_issue(client):
    resp = client.post("/api/draft/export", data={"title": "民事起诉状", "body": "原告：张三"})
    assert resp.status_code == 200


def test_draft_export_missing_params_422(client):
    resp = client.post("/api/draft/export", data={"title": "只有标题"})
    assert resp.status_code == 422


# ---------- 防回归：知识库chunk元数据契约（Guard比对依赖条号规范化） ----------
def test_chunk_metadata_contract_for_guard():
    c = make_chunk("中华人民共和国测试法", "第五百零九条", "当事人应当按照约定全面履行自己的义务。")
    assert c.article_no == "第五百零九条"
    assert c.chunk_id == "中华人民共和国测试法|第五百零九条"
    assert c.metadata["status"] == "现行有效"
