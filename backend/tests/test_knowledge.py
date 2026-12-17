# -*- coding: utf-8 -*-
"""知识库管理接口测试。

数据全部由夹具现造：测试跑在独立的临时 SQLite 上，不依赖也不影响
真实 MySQL 里的 129 部法律 / 10691 条法条。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.models.kb import KbArticle, KbDocument, KbLaw

from .conftest import auth_header

PREFIX = "/api/v1/kb"

LAW_TEXT = """中华人民共和国测试示例法

第一章 总则

第一条 为了规范测试用例的编写，保证接口行为可重复验证，制定本法。
第二条 本法适用于知识库接口的自动化测试场景。

第二章 数据管理

第三条 测试数据应当在每个用例执行前清空，避免相互污染。
第四条 导入接口解析出的法条数量应当与正文条号数量一致。
"""


@pytest.fixture(autouse=True)
def _clean_kb(db):
    """用例前后都清空知识库三张表。

    只在用例前清会让本文件最后一条用例的数据残留给后续测试文件，
    因此收尾也清一次，保证与其它测试文件互不污染。
    """

    def _wipe() -> None:
        for model in (KbArticle, KbDocument, KbLaw):
            db.query(model).delete()
        db.commit()

    _wipe()
    yield db
    _wipe()


@pytest.fixture()
def kb_seed(db):
    """最小知识库：1 部法律 + 2 条法条。"""
    law = KbLaw(
        law_name="中华人民共和国民法典",
        short_name="民法典",
        law_level="法律",
        domain="民事",
        status="现行有效",
        article_count=2,
    )
    db.add(law)
    db.flush()
    db.add_all(
        [
            KbArticle(
                law_id=law.id,
                article_no="第一条",
                article_index=1,
                chapter="第一章 基本规定",
                content="为了保护民事主体的合法权益，调整民事关系，维护社会和经济秩序，制定本法。",
                char_count=38,
                status="现行有效",
            ),
            KbArticle(
                law_id=law.id,
                article_no="第四百九十六条",
                article_index=496,
                chapter="第二章 合同的订立",
                content="格式条款是当事人为了重复使用而预先拟定，并在订立合同时未与对方协商的条款。",
                char_count=38,
                status="现行有效",
            ),
        ]
    )
    db.commit()
    db.refresh(law)
    return law


# --------------------------------------------------------------------------- #
# 权限
# --------------------------------------------------------------------------- #
def test_laws_requires_login(client: TestClient):
    assert client.get(f"{PREFIX}/laws").status_code == 401


def test_search_requires_login(client: TestClient):
    assert client.get(f"{PREFIX}/search", params={"q": "试用期"}).status_code == 401


def test_import_forbidden_for_individual(client: TestClient, individual_user: dict):
    resp = client.post(
        f"{PREFIX}/laws/import",
        json={"law_name": "中华人民共和国测试示例法", "content": LAW_TEXT},
        headers=auth_header(individual_user),
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_reindex_forbidden_for_enterprise(client: TestClient, enterprise_user: dict):
    resp = client.post(f"{PREFIX}/reindex", headers=auth_header(enterprise_user))
    assert resp.status_code == 403


# --------------------------------------------------------------------------- #
# 法律列表 / 详情
# --------------------------------------------------------------------------- #
def test_list_laws(client: TestClient, individual_user: dict, kb_seed):
    resp = client.get(f"{PREFIX}/laws", headers=auth_header(individual_user))
    body = resp.json()
    assert body["code"] == 0
    data = body["data"]
    assert data["total"] == 1
    assert data["items"][0]["law_name"] == "中华人民共和国民法典"
    assert data["items"][0]["article_count"] == 2


def test_list_laws_keyword_and_domain(client: TestClient, individual_user: dict, kb_seed):
    h = auth_header(individual_user)
    assert client.get(f"{PREFIX}/laws", params={"keyword": "民法典"}, headers=h).json()["data"]["total"] == 1
    assert client.get(f"{PREFIX}/laws", params={"keyword": "劳动合同"}, headers=h).json()["data"]["total"] == 0
    assert client.get(f"{PREFIX}/laws", params={"domain": "民事"}, headers=h).json()["data"]["total"] == 1
    assert client.get(f"{PREFIX}/laws", params={"domain": "劳动"}, headers=h).json()["data"]["total"] == 0


def test_law_detail_with_chapters(client: TestClient, individual_user: dict, kb_seed):
    resp = client.get(f"{PREFIX}/laws/{kb_seed.id}", headers=auth_header(individual_user))
    data = resp.json()["data"]
    assert data["law_name"] == "中华人民共和国民法典"
    assert data["actual_article_count"] == 2
    assert [c["chapter"] for c in data["chapters"]] == ["第一章 基本规定", "第二章 合同的订立"]
    assert data["first_article_index"] == 1
    assert data["last_article_index"] == 496


def test_law_detail_not_found(client: TestClient, individual_user: dict):
    resp = client.get(f"{PREFIX}/laws/99999", headers=auth_header(individual_user))
    assert resp.status_code == 404
    assert resp.json()["code"] == 40401


# --------------------------------------------------------------------------- #
# 法条列表 / 详情
# --------------------------------------------------------------------------- #
def test_list_articles_ordered(client: TestClient, individual_user: dict, kb_seed):
    resp = client.get(
        f"{PREFIX}/articles", params={"law_id": kb_seed.id}, headers=auth_header(individual_user)
    )
    data = resp.json()["data"]
    assert data["total"] == 2
    assert [x["article_no"] for x in data["items"]] == ["第一条", "第四百九十六条"]
    assert data["items"][0]["law_name"] == "中华人民共和国民法典"


def test_list_articles_keyword(client: TestClient, individual_user: dict, kb_seed):
    resp = client.get(
        f"{PREFIX}/articles", params={"keyword": "格式条款"}, headers=auth_header(individual_user)
    )
    data = resp.json()["data"]
    assert data["total"] == 1
    assert data["items"][0]["article_no"] == "第四百九十六条"


def test_article_detail(client: TestClient, individual_user: dict, kb_seed, db):
    art = db.query(KbArticle).filter(KbArticle.article_no == "第四百九十六条").one()
    resp = client.get(f"{PREFIX}/articles/{art.id}", headers=auth_header(individual_user))
    data = resp.json()["data"]
    assert data["article_no"] == "第四百九十六条"
    assert data["law_short_name"] == "民法典"
    assert data["law_domain"] == "民事"
    assert data["superseded_by"] is None


def test_article_detail_not_found(client: TestClient, individual_user: dict):
    assert client.get(f"{PREFIX}/articles/99999", headers=auth_header(individual_user)).status_code == 404


# --------------------------------------------------------------------------- #
# 导入
# --------------------------------------------------------------------------- #
def test_import_law(client: TestClient, admin_user: dict, db):
    resp = client.post(
        f"{PREFIX}/laws/import",
        json={"law_name": "中华人民共和国测试示例法", "content": LAW_TEXT, "domain": "民事"},
        headers=auth_header(admin_user),
    )
    body = resp.json()
    assert body["code"] == 0, body
    data = body["data"]
    assert data["created"] is True
    assert data["article_count"] == 4
    assert data["skipped_duplicated"] == 0
    assert data["need_reindex"] is True

    law = db.query(KbLaw).filter(KbLaw.law_name == "中华人民共和国测试示例法").one()
    assert law.article_count == 4
    assert db.query(KbArticle).filter(KbArticle.law_id == law.id).count() == 4
    doc = db.query(KbDocument).filter(KbDocument.law_id == law.id).one()
    assert doc.ingest_status == "SUCCESS"


def test_import_conflict_without_overwrite(client: TestClient, admin_user: dict):
    h = auth_header(admin_user)
    payload = {"law_name": "中华人民共和国测试示例法", "content": LAW_TEXT}
    assert client.post(f"{PREFIX}/laws/import", json=payload, headers=h).json()["code"] == 0

    resp = client.post(f"{PREFIX}/laws/import", json=payload, headers=h)
    assert resp.status_code == 409
    assert resp.json()["code"] == 40901


def test_import_overwrite_replaces_articles(client: TestClient, admin_user: dict, db):
    h = auth_header(admin_user)
    payload = {"law_name": "中华人民共和国测试示例法", "content": LAW_TEXT}
    client.post(f"{PREFIX}/laws/import", json=payload, headers=h)

    short_text = """第一章 总则
第一条 覆盖导入后只保留这一条，其余旧法条应被清空。
"""
    resp = client.post(
        f"{PREFIX}/laws/import", json={**payload, "content": short_text, "overwrite": True}, headers=h
    )
    data = resp.json()["data"]
    assert data["created"] is False
    assert data["article_count"] == 1
    law = db.query(KbLaw).filter(KbLaw.law_name == "中华人民共和国测试示例法").one()
    assert law.article_count == 1
    assert db.query(KbArticle).filter(KbArticle.law_id == law.id).count() == 1


def test_import_rejects_text_without_articles(client: TestClient, admin_user: dict):
    resp = client.post(
        f"{PREFIX}/laws/import",
        json={"law_name": "中华人民共和国测试示例法", "content": "这是一段没有任何条号的说明文字，" * 5},
        headers=auth_header(admin_user),
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 40001


def test_import_rejects_bad_domain(client: TestClient, admin_user: dict):
    resp = client.post(
        f"{PREFIX}/laws/import",
        json={"law_name": "中华人民共和国测试示例法", "content": LAW_TEXT, "domain": "外星法"},
        headers=auth_header(admin_user),
    )
    assert resp.status_code in (400, 422)


def test_import_dedup_duplicated_article_no(client: TestClient, admin_user: dict, db):
    dup_text = """第一条 本条用于验证重复条号的处理策略，保留首个。
第一条 本条条号与上一条重复，应当被跳过。
第二条 本条条号不重复，应当正常入库。
"""
    resp = client.post(
        f"{PREFIX}/laws/import",
        json={"law_name": "中华人民共和国测试示例法", "content": dup_text},
        headers=auth_header(admin_user),
    )
    data = resp.json()["data"]
    assert data["article_count"] == 2
    assert data["skipped_duplicated"] == 1
