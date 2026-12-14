# -*- coding: utf-8 -*-
"""pytest 全局夹具。

关键设计：**测试用独立 SQLite 文件**，不碰开发库与生产库。
环境变量必须在 import app 之前设置——settings 是模块级单例，晚了就改不动了。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

_TEST_DB = Path(tempfile.gettempdir()) / "legal_agent_test.db"
if _TEST_DB.exists():
    try:
        _TEST_DB.unlink()
    except PermissionError:
        pass

os.environ["DATABASE_URL"] = f"sqlite+pysqlite:///{_TEST_DB.as_posix()}"
os.environ["WARMUP_RAG"] = "false"
os.environ["JWT_SECRET"] = "test-secret-only-for-pytest-0123456789abcdef"
os.environ["BCRYPT_ROUNDS"] = "4"  # 测试环境降轮数，否则每次哈希 0.3 秒
os.environ["REDIS_URL"] = ""
# 关键：测试绝不能消耗真实大模型额度。环境变量优先级高于 .env，
# 置空后即使项目根 .env 配了 key 也不会被测试读到。
os.environ["LLM_API_KEY"] = ""

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.models  # noqa: F401,E402  —— 必须在取实例前导入，确保 16 张表已注册
from app.core.cache import reset_cache  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.main import app as fastapi_app  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _prepare_database():
    """建表 + 初始化角色，整个测试会话只做一次。"""
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    from app.models.sys import ROLE_ADMIN, ROLE_ENTERPRISE, ROLE_INDIVIDUAL, SysRole

    db = SessionLocal()
    try:
        db.add_all(
            [
                SysRole(role_code=ROLE_ADMIN, role_name="管理员"),
                SysRole(role_code=ROLE_ENTERPRISE, role_name="企业用户"),
                SysRole(role_code=ROLE_INDIVIDUAL, role_name="个人用户"),
            ]
        )
        db.commit()
    finally:
        db.close()

    yield

    Base.metadata.drop_all(engine)


@pytest.fixture(autouse=True)
def _clean_biz_tables():
    """每个用例前清空业务表，保证计数类断言可重复、用例互不污染。

    只删业务与日志数据，保留角色与用户（用户由各夹具按名字复用）。
    """
    from app.models.biz import (
        BizClauseRisk, BizComplianceReport, BizConsultRecord, BizDraftDoc,
        BizReviewEvidence, BizReviewReport, BizReviewTask,
    )
    from app.models.sys import SysLlmTrace, SysOperationLog
    from app.services.review_service import drain_executor

    # 清表前先等上一用例提交的后台审查线程收尾：
    # SQLite 清空 biz_review_task 后主键从 1 重新分配，若旧线程仍在跑，
    # 它的 UPDATE 会落到新任务的行上（或匹配 0 行报 StaleDataError）。
    drain_executor(timeout=30)

    session = SessionLocal()
    try:
        for model in (BizReviewEvidence, BizClauseRisk, BizReviewReport, BizReviewTask,
                      BizConsultRecord, BizDraftDoc, BizComplianceReport,
                      SysOperationLog, SysLlmTrace):
            session.query(model).delete()
        session.commit()
    finally:
        session.close()
    yield


@pytest.fixture(autouse=True)
def _clean_cache():
    reset_cache()
    yield
    reset_cache()


@pytest.fixture(autouse=True)
def _no_real_llm(request, monkeypatch):
    """全局护栏：默认测试集一律不调用真实大模型。

    原因有二：一是会消耗额度，二是结果不可复现。需要真实链路的用例
    打 @pytest.mark.integration，本夹具会自动让行。
    """
    if request.node.get_closest_marker("integration"):
        yield
        return

    from app.agents import FinalOutput, GuardCheckResult
    from app.services import review_service

    class _StubRouter:
        def dispatch(self, *args, **kwargs):
            return FinalOutput(
                business_mode="A",
                data={
                    "doc_name": "stub",
                    "our_role": "甲方",
                    "doc_type": "通用合同",
                    "clauses": [
                        {
                            "clause_id": "1",
                            "clause_text": "示例条款",
                            "risk_level": "低风险",
                            "risk_type": "需要留意",
                            "stance": "neutral",
                            "quoted_span": "示例条款",
                            "position": "第一条",
                            "risk_interpretation": "示例解读",
                            "suggestion": "示例建议",
                            "plain_explanation": "示例说明",
                            "evidences": [],
                        }
                    ],
                    "risk_summary": {"total": 1, "high": 0, "medium": 0, "low": 1},
                    "fairness": {"grade": "B", "rationale": "桩数据"},
                    "overall_summary": "桩数据报告",
                },
                guard=GuardCheckResult(passed=True, message="stub"),
                disclaimer="测试用桩数据",
            )

    monkeypatch.setattr(review_service, "_get_router", lambda: _StubRouter())
    yield


@pytest.fixture()
def client() -> TestClient:
    with TestClient(fastapi_app) as c:
        yield c


@pytest.fixture()
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _register(client: TestClient, username: str, role: str = "INDIVIDUAL", password: str = "test123456"):
    """注册；若账号已存在则直接登录（测试夹具可重复调用）。"""
    payload = {
        "username": username,
        "password": password,
        "role": role,
        "real_name": username,
    }
    if role == "ENTERPRISE":
        payload["company_name"] = f"{username}科技有限公司"
    resp = client.post("/api/v1/auth/register", json=payload)
    if resp.status_code == 409:
        resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
        assert resp.status_code == 200, resp.text
    else:
        assert resp.status_code == 200, resp.text
    return resp.json()["data"]


@pytest.fixture()
def individual_user(client: TestClient):
    return _register(client, "alice", "INDIVIDUAL")


@pytest.fixture()
def enterprise_user(client: TestClient):
    return _register(client, "bob", "ENTERPRISE")


@pytest.fixture()
def admin_user(client: TestClient, db):
    """管理员由种子脚本创建，这里建一个测试管理员（幂等）。"""
    from app.core.security import hash_password
    from app.models.sys import ROLE_ADMIN, SysRole, SysUser, SysUserRole

    user = db.query(SysUser).filter(SysUser.username == "root_admin").first()
    if user is None:
        user = SysUser(username="root_admin", password_hash=hash_password("admin123456"), status=1)
        db.add(user)
        db.flush()
        role = db.query(SysRole).filter(SysRole.role_code == ROLE_ADMIN).one()
        db.add(SysUserRole(user_id=user.id, role_id=role.id))
        db.commit()

    resp = client.post("/api/v1/auth/login", json={"username": "root_admin", "password": "admin123456"})
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def auth_header(token_payload: dict) -> dict:
    return {"Authorization": f"Bearer {token_payload['access_token']}"}
