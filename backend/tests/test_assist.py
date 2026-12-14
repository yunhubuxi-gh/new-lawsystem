# -*- coding: utf-8 -*-
"""S2 接口测试：咨询（B/E）/ 文书（C）/ 合规体检（D）/ 工作台统计。

一律使用桩路由器，不消耗真实模型额度。
"""
from __future__ import annotations

import pytest

from app.services import review_service
from tests.conftest import auth_header


def _make_stub(business_mode: str, data: dict):
    """按模式返回固定数据的桩路由器。"""
    from app.agents import FinalOutput, GuardCheckResult

    class _Stub:
        def dispatch(self, *args, **kwargs):
            return FinalOutput(
                business_mode=business_mode,
                data=data,
                guard=GuardCheckResult(passed=True, message="stub"),
                disclaimer="测试用桩数据",
            )

    return _Stub()


@pytest.fixture()
def consult_stub(monkeypatch):
    monkeypatch.setattr(
        review_service, "_get_router",
        lambda: _make_stub("B", {
            "business_mode": "B",
            "case_summary_plain": "未签书面劳动合同，可主张二倍工资。",
            "evidence_checklist": [{"item": "工资流水", "why": "证明劳动关系", "how_to_get": "银行打印"}],
            "action_route": [{"step": 1, "name": "协商", "materials": ["工资流水"],
                              "channel": "与单位协商", "plain_guide": "先谈", "evidences": []}],
            "public_resources": ["12348 法律援助"],
        }),
    )


@pytest.fixture()
def draft_stub(monkeypatch):
    monkeypatch.setattr(
        review_service, "_get_router",
        lambda: _make_stub("C", {
            "business_mode": "C",
            "doc_type": "起诉状",
            "title": "民事起诉状",
            "body": "原告：张三\n被告：李四\n诉讼请求：偿还借款 10000 元。",
            "clause_notes": [],
            "fill_hints": ["补充被告身份证号"],
        }),
    )


@pytest.fixture()
def compliance_stub(monkeypatch):
    monkeypatch.setattr(
        review_service, "_get_router",
        lambda: _make_stub("D", {
            "business_mode": "D",
            "subject_type": "enterprise",
            "risk_items": [
                {"risk_name": "未签书面劳动合同", "plain_explanation": "违法",
                 "severity": "高", "suggestion": "立即补签", "evidences": []},
                {"risk_name": "考勤记录缺失", "plain_explanation": "举证不利",
                 "severity": "中", "suggestion": "补齐记录", "evidences": []},
                {"risk_name": "制度未公示", "plain_explanation": "程序瑕疵",
                 "severity": "低", "suggestion": "补公示", "evidences": []},
            ],
            "summary": "存在三项用工合规风险。",
        }),
    )


class TestConsult:
    def test_ask_b_and_persist(self, client, individual_user, consult_stub):
        resp = client.post(
            "/api/v1/assist/consult/ask",
            json={"question": "公司没签劳动合同，我能主张什么？", "mode": "B"},
            headers=auth_header(individual_user),
        )
        assert resp.status_code == 200, resp.text
        d = resp.json()["data"]
        assert d["business_mode"] == "B"
        assert d["guard_status"] == "PASSED"
        assert d["session_id"] and len(d["session_id"]) == 36
        assert d["answer"]["evidence_checklist"][0]["item"] == "工资流水"

        # 记录可查
        got = client.get(f"/api/v1/assist/consult/records/{d['id']}", headers=auth_header(individual_user))
        assert got.status_code == 200
        assert "二倍工资" in got.json()["data"]["answer"]["data"]["case_summary_plain"]

    def test_records_pagination(self, client, individual_user, consult_stub):
        for i in range(3):
            client.post("/api/v1/assist/consult/ask", json={"question": f"第{i}个问题：工资拖欠怎么办"},
                        headers=auth_header(individual_user))
        resp = client.get("/api/v1/assist/consult/records?page=1&page_size=2",
                          headers=auth_header(individual_user))
        body = resp.json()["data"]
        assert body["total"] == 3          # 分页接口统一包在 data 里
        assert len(body["items"]) == 2

    def test_cross_user_denied(self, client, individual_user, enterprise_user, consult_stub):
        resp = client.post("/api/v1/assist/consult/ask",
                           json={"question": "别人看不到我的咨询记录吧？"},
                           headers=auth_header(individual_user))
        rid = resp.json()["data"]["id"]
        got = client.get(f"/api/v1/assist/consult/records/{rid}", headers=auth_header(enterprise_user))
        assert got.status_code == 404

    def test_bad_mode_rejected(self, client, individual_user):
        resp = client.post("/api/v1/assist/consult/ask", json={"question": "随便问问什么情况", "mode": "Z"},
                           headers=auth_header(individual_user))
        assert resp.status_code == 400   # 项目统一用 400 表示参数校验失败


class TestDraft:
    def test_generate_and_export(self, client, individual_user, draft_stub):
        resp = client.post(
            "/api/v1/assist/draft/generate",
            json={"doc_type": "起诉状", "facts": "2025年1月借给李四1万元，到期未还。"},
            headers=auth_header(individual_user),
        )
        assert resp.status_code == 200, resp.text
        d = resp.json()["data"]
        assert d["status"] == "DRAFT"
        assert "诉讼请求" in d["body"]
        assert d["fill_hints"]

        exp = client.get(f"/api/v1/assist/draft/docs/{d['id']}/export", headers=auth_header(individual_user))
        assert exp.status_code == 200
        assert "wordprocessingml" in exp.headers["content-type"]
        assert exp.content[:2] == b"PK"  # docx 本质是 zip

        # 导出后可读回
        import io
        import docx as _docx
        doc = _docx.Document(io.BytesIO(exp.content))
        text = "\n".join(p.text for p in doc.paragraphs)
        assert "民事起诉状" in text and "诉讼请求" in text

    def test_unsupported_doc_type(self, client, individual_user):
        resp = client.post("/api/v1/assist/draft/generate",
                           json={"doc_type": "情书", "facts": "这是一段足够长的案情描述内容。"},
                           headers=auth_header(individual_user))
        assert resp.status_code == 400   # 项目统一用 400 表示参数校验失败

    def test_empty_body_not_persisted(self, client, individual_user, monkeypatch):
        monkeypatch.setattr(review_service, "_get_router",
                            lambda: _make_stub("C", {"business_mode": "C", "body": ""}))
        resp = client.post("/api/v1/assist/draft/generate",
                           json={"doc_type": "律师函", "facts": "对方拖欠货款三万元，多次催告无果。"},
                           headers=auth_header(individual_user))
        assert resp.status_code == 422
        lst = client.get("/api/v1/assist/draft/docs", headers=auth_header(individual_user))
        assert lst.json()["data"]["total"] == 0


class TestCompliance:
    def test_check_scoring(self, client, individual_user, compliance_stub):
        resp = client.post(
            "/api/v1/assist/compliance/check",
            json={"subject_type": "enterprise", "industry": "餐饮", "scale": "小型",
                  "answers": {"contract": "未签书面合同"}},
            headers=auth_header(individual_user),
        )
        assert resp.status_code == 200, resp.text
        d = resp.json()["data"]
        # 100 - 15(高) - 8(中) - 3(低) = 74
        assert d["score"] == 74
        assert len(d["risk_items"]) == 3
        assert d["subject_type"] == "enterprise"

        got = client.get(f"/api/v1/assist/compliance/reports/{d['id']}", headers=auth_header(individual_user))
        assert got.status_code == 200
        assert got.json()["data"]["detail"]["summary"].startswith("存在三项")


class TestFailurePath:
    def test_llm_error_raises_not_saves(self, client, individual_user, monkeypatch):
        """模型未配置时原链路返回 review_error，必须报错且不落库。"""
        monkeypatch.setattr(review_service, "_get_router",
                            lambda: _make_stub("A", {"review_error": "未配置 LLM_API_KEY"}))
        resp = client.post("/api/v1/assist/consult/ask", json={"question": "被拖欠工资三个月怎么维权"},
                           headers=auth_header(individual_user))
        assert resp.status_code == 422
        assert "未配置" in resp.json()["message"]
        lst = client.get("/api/v1/assist/consult/records", headers=auth_header(individual_user))
        assert lst.json()["data"]["total"] == 0


class TestDashboard:
    def test_counts(self, client, individual_user, consult_stub, draft_stub):
        client.post("/api/v1/assist/consult/ask", json={"question": "公司拖欠工资两个月了怎么办"},
                    headers=auth_header(individual_user))
        client.post("/api/v1/assist/draft/generate",
                    json={"doc_type": "起诉状", "facts": "借款一万元到期未还，有转账记录。"},
                    headers=auth_header(individual_user))
        resp = client.get("/api/v1/assist/stats/dashboard", headers=auth_header(individual_user))
        d = resp.json()["data"]
        assert d["consult_total"] == 1
        assert d["draft_total"] == 1
        assert isinstance(d["review_total"], int)  # 审查任务由后台线程产生，此处只校类型
        assert len(d["recent_drafts"]) == 1

    def test_recent_tasks_shape(self, client, individual_user, db):
        """补测 recent_tasks 序列化：任务表没有 risk_level 列，曾因此 500。"""
        from app.models.biz import BizReviewTask
        from app.models.sys import SysUser

        u = db.query(SysUser).filter(SysUser.username == "alice").one()
        db.add(BizReviewTask(task_no="T-TEST-1", user_id=u.id, doc_name="a.txt",
                             our_role="甲方", status="SUCCESS", progress=100))
        db.commit()

        d = client.get("/api/v1/assist/stats/dashboard", headers=auth_header(individual_user)).json()["data"]
        assert d["review_total"] == 1
        assert d["recent_tasks"][0]["doc_name"] == "a.txt"
        assert "progress" in d["recent_tasks"][0]
