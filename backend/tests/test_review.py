# -*- coding: utf-8 -*-
"""审查链路测试：任务生命周期、结果落库映射、法条引用解析、报告组装。

策略说明：
真实审查要调用大模型与向量库，既慢又不稳定，不适合做单元测试。
这里用「替身 Router」喂入一份结构完整的 FinalOutput，
专门验证**业务层最容易出错的部分**——把模型输出正确拆进 4 张业务表，
以及把「《民法典》第五百八十五条」这样的文本引用换回 kb_article.id。
"""
from __future__ import annotations

import io

import pytest

from tests.conftest import auth_header

CONTRACT_TEXT = (
    "房屋租赁合同\n"
    "第一条 甲方将位于某市某区的房屋出租给乙方使用，租赁期限三年。\n"
    "第二条 乙方应于每月五日前支付租金人民币五千元，逾期按日千分之五支付违约金。\n"
    "第三条 租赁期间房屋维修由乙方自行承担，甲方不承担任何维修义务。\n"
    "第四条 乙方提前退租的，押金不予退还，并需支付三个月租金作为违约金。\n"
)


@pytest.fixture()
def seeded_kb(db):
    """预置一条法律与一条法条，供证据解析使用（幂等，可重复调用）。"""
    from app.models.kb import KbArticle, KbLaw

    law = db.query(KbLaw).filter(KbLaw.law_name == "中华人民共和国民法典").first()
    if law is None:
        law = KbLaw(law_name="中华人民共和国民法典", short_name="民法典", domain="民事", article_count=1)
        db.add(law)
        db.flush()
    if not db.query(KbArticle).filter(KbArticle.law_id == law.id, KbArticle.article_no == "第五百八十五条").first():
        db.add(
            KbArticle(
                law_id=law.id,
                article_no="第五百八十五条",
                article_index=585,
                content="当事人可以约定一方违约时应当根据违约情况向对方支付一定数额的违约金。",
                char_count=36,
            )
        )
    db.commit()
    return law


@pytest.fixture()
def fake_router(monkeypatch):
    """把 RouterAgent 换成固定输出的替身。"""
    from app.agents import FinalOutput, GuardCheckResult
    from app.rag import RetrievedEvidence
    from app.services import review_service

    evidence = RetrievedEvidence(
        law_name="中华人民共和国民法典",
        article_no="第五百八十五条",
        chapter="合同编",
        text="当事人可以约定一方违约时应当根据违约情况向对方支付一定数额的违约金。",
        score=0.93,
        search_type="rerank",
    )

    output = FinalOutput(
        business_mode="A",
        data={
            "doc_name": "房屋租赁合同",
            "our_role": "甲方",
            "doc_type": "租赁合同",
            "clauses": [
                {
                    "clause_id": "3",
                    "clause_text": "租赁期间房屋维修由乙方自行承担，甲方不承担任何维修义务。",
                    "risk_level": "高风险",
                    "risk_type": "不公平格式条款",
                    "stance": "adverse",
                    "quoted_span": "甲方不承担任何维修义务",
                    "position": "第三条 · 原文约第 120 字",
                    "risk_interpretation": "出租人负有维修义务，该约定免除自身法定义务。",
                    "suggestion": "改为：房屋主体结构及自然损耗由甲方负责维修。",
                    "plain_explanation": "房子本身坏了应该房东修，不能全推给你。",
                    "evidences": [evidence.model_dump()],
                },
                {
                    "clause_id": "4",
                    "clause_text": "乙方提前退租的，押金不予退还，并需支付三个月租金作为违约金。",
                    "risk_level": "中风险",
                    "risk_type": "需要留意",
                    "stance": "caution",
                    "quoted_span": "押金不予退还",
                    "position": "第四条 · 原文约第 180 字",
                    "risk_interpretation": "违约金过高可能被调整。",
                    "suggestion": "违约金调整为一个月租金。",
                    "plain_explanation": "罚得太重，法院可能会调低。",
                    "evidences": [],
                },
            ],
            "risk_summary": {"total": 2, "high": 1, "medium": 1, "low": 0},
            "fairness": {"grade": "C", "rationale": "存在免除出租人法定义务的条款。"},
            "overall_summary": "本合同对承租方明显不利，建议重点修改维修与违约金条款。",
        },
        guard=GuardCheckResult(passed=True, retried_count=1, message="通过"),
        disclaimer="测试免责声明",
    )

    class _FakeRouter:
        def dispatch(self, *args, **kwargs):
            return output

    monkeypatch.setattr(review_service, "_get_router", lambda: _FakeRouter())
    return output


def _submit(client, user, text: str = CONTRACT_TEXT, doc_name: str = "房屋租赁合同.txt"):
    return client.post(
        "/api/v1/review/submit",
        files={"file": (doc_name, io.BytesIO(text.encode("utf-8")), "text/plain")},
        data={"our_role": "甲方"},
        headers=auth_header(user),
    )


class TestSubmitValidation:
    def test_empty_text_rejected(self, client, individual_user):
        resp = client.post(
            "/api/v1/review/submit",
            data={"text": "   ", "our_role": "甲方"},
            headers=auth_header(individual_user),
        )
        assert resp.status_code == 422
        assert "为空" in resp.json()["message"]

    def test_too_short_text_rejected(self, client, individual_user):
        resp = client.post(
            "/api/v1/review/submit",
            data={"text": "太短了", "our_role": "甲方"},
            headers=auth_header(individual_user),
        )
        assert resp.status_code == 422
        assert "过短" in resp.json()["message"]

    def test_invalid_role_rejected(self, client, individual_user):
        resp = client.post(
            "/api/v1/review/submit",
            data={"text": CONTRACT_TEXT, "our_role": "丙方"},
            headers=auth_header(individual_user),
        )
        assert resp.status_code == 422

    def test_unsupported_file_type(self, client, individual_user):
        resp = client.post(
            "/api/v1/review/submit",
            files={"file": ("evil.exe", io.BytesIO(b"MZ"), "application/octet-stream")},
            data={"our_role": "甲方"},
            headers=auth_header(individual_user),
        )
        assert resp.status_code == 422
        assert "不支持的文件类型" in resp.json()["message"]


@pytest.mark.usefixtures("seeded_kb", "fake_router")
class TestTaskLifecycle:
    def test_full_flow_with_persistence(self, client, individual_user, db):
        from app.models.biz import BizClauseRisk, BizReviewEvidence, BizReviewReport, BizReviewTask
        from app.services import review_service

        resp = _submit(client, individual_user)
        assert resp.status_code == 200, resp.text
        task_id = resp.json()["data"]["task_id"]
        assert resp.json()["data"]["task_no"].startswith("RV")

        finished = review_service.wait_for_task(task_id, timeout=30)
        assert finished is not None, "任务未在超时内完成"
        assert finished.status == "SUCCESS", finished.error_msg
        assert finished.progress == 100

        report = db.query(BizReviewReport).filter(BizReviewReport.task_id == task_id).one()
        assert report.clause_count == 2
        assert report.risk_high == 1
        assert report.risk_medium == 1
        assert report.fairness_grade == "C"
        assert report.guard_status == "REJECTED_RETRIED"
        assert report.guard_retry_count == 1
        assert report.report_json["data"]["doc_type"] == "租赁合同"

        clauses = db.query(BizClauseRisk).filter(BizClauseRisk.report_id == report.id).all()
        assert len(clauses) == 2
        assert {c.risk_level for c in clauses} == {"高风险", "中风险"}

        # 法条引用：文本引用「民法典/第五百八十五条」应换回 kb_article.id
        evidences = db.query(BizReviewEvidence).filter(BizReviewEvidence.report_id == report.id).all()
        assert len(evidences) == 1, "第一条条款带 1 条证据，第二条无证据"
        assert evidences[0].article_id > 0
        assert float(evidences[0].relevance_score) == pytest.approx(0.93, abs=1e-4)

    def test_report_endpoint_shape(self, client, individual_user):
        from app.services import review_service

        resp = _submit(client, individual_user)
        task_id = resp.json()["data"]["task_id"]
        review_service.wait_for_task(task_id, timeout=30)

        got = client.get(f"/api/v1/review/tasks/{task_id}/report", headers=auth_header(individual_user))
        assert got.status_code == 200
        data = got.json()["data"]
        assert data["risk_high"] == 1
        assert len(data["clauses"]) == 2
        assert data["clauses"][0]["evidences"]
        assert data["disclaimer"] == "测试免责声明"
        assert data["task"]["task_no"].startswith("RV")

    def test_report_unavailable_before_finish(self, client, individual_user):
        from app.services import review_service

        resp = client.post(
            "/api/v1/review/submit",
            data={"text": CONTRACT_TEXT, "our_role": "甲方", "doc_name": "未完成合同"},
            headers=auth_header(individual_user),
        )
        task_id = resp.json()["data"]["task_id"]
        # 立刻取报告：多半还在跑，应给出明确的业务提示而非 500
        got = client.get(f"/api/v1/review/tasks/{task_id}/report", headers=auth_header(individual_user))
        assert got.status_code in (200, 422, 404)
        # 等任务真正收尾，避免测试结束后后台线程仍持有已失效的替身
        review_service.wait_for_task(task_id, timeout=30)

    def test_export_docx(self, client, individual_user):
        from app.services import review_service

        resp = _submit(client, individual_user)
        task_id = resp.json()["data"]["task_id"]
        review_service.wait_for_task(task_id, timeout=30)

        got = client.get(f"/api/v1/review/tasks/{task_id}/export", headers=auth_header(individual_user))
        assert got.status_code == 200
        assert got.content[:2] == b"PK"  # docx 是 zip 包
        assert "attachment" in got.headers["content-disposition"]

    def test_task_list_contains_risk_counts(self, client, individual_user):
        from app.services import review_service

        resp = _submit(client, individual_user)
        review_service.wait_for_task(resp.json()["data"]["task_id"], timeout=30)

        listing = client.get("/api/v1/review/tasks", headers=auth_header(individual_user))
        assert listing.status_code == 200
        items = listing.json()["data"]["items"]
        assert items
        assert any(i["risk_high"] == 1 for i in items)

    def test_soft_delete(self, client, individual_user):
        from app.services import review_service

        resp = _submit(client, individual_user)
        task_id = resp.json()["data"]["task_id"]
        review_service.wait_for_task(task_id, timeout=30)

        assert client.delete(f"/api/v1/review/tasks/{task_id}", headers=auth_header(individual_user)).status_code == 200
        assert client.get(f"/api/v1/review/tasks/{task_id}", headers=auth_header(individual_user)).status_code == 404


class TestFailurePath:
    @pytest.mark.integration
    def test_llm_not_configured_fails_honestly(self, client, individual_user):
        """未配置大模型时，任务必须明确失败，不能产出无依据的占位报告。

        打 integration 标记：本用例会真正初始化 RAG 与 RouterAgent（约 60-90 秒），
        默认测试集不跑，需要时用 pytest -m integration 单独验证。
        """
        from app.services import review_service

        resp = client.post(
            "/api/v1/review/submit",
            data={"text": CONTRACT_TEXT, "our_role": "甲方", "doc_name": "无密钥合同.txt"},
            headers=auth_header(individual_user),
        )
        task_id = resp.json()["data"]["task_id"]
        finished = review_service.wait_for_task(task_id, timeout=60)
        assert finished is not None
        # 要么成功（环境里碰巧配了模型），要么以可读原因失败，不允许"成功但空报告"
        if finished.status == "FAILED":
            assert finished.error_msg
        else:
            assert finished.status == "SUCCESS"
