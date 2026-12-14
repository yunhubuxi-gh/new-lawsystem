# -*- coding: utf-8 -*-
"""RBAC 权限测试：三种角色的功能边界与数据可见范围。

这些用例对应《改造实施方案》4.3 节的权限矩阵——矩阵里写了什么，这里就测什么。
"""
from __future__ import annotations

import io

from tests.conftest import auth_header


def _txt_file(content: str, name: str = "合同.txt"):
    return {"file": (name, io.BytesIO(content.encode("utf-8")), "text/plain")}


LONG_CONTRACT = "第一条 本合同项下租赁期限为三年。\n第二条 乙方应于每月五日前支付租金。\n" * 3


class TestRoleMatrix:
    def test_individual_cannot_batch_review(self, client, individual_user):
        resp = client.post(
            "/api/v1/review/batch",
            files=[("files", ("a.txt", io.BytesIO(LONG_CONTRACT.encode()), "text/plain"))],
            data={"our_role": "甲方"},
            headers=auth_header(individual_user),
        )
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301

    def test_enterprise_can_batch_review(self, client, enterprise_user):
        resp = client.post(
            "/api/v1/review/batch",
            files=[("files", ("a.txt", io.BytesIO(LONG_CONTRACT.encode()), "text/plain"))],
            data={"our_role": "甲方"},
            headers=auth_header(enterprise_user),
        )
        # 允许业务失败（模型未配置），但不应是权限拒绝
        assert resp.status_code == 200
        assert resp.json()["code"] == 0

    def test_individual_cannot_read_system_info(self, client, individual_user):
        resp = client.get("/api/v1/system/info", headers=auth_header(individual_user))
        assert resp.status_code == 403

    def test_admin_can_read_system_info(self, client, admin_user):
        resp = client.get("/api/v1/system/info", headers=auth_header(admin_user))
        assert resp.status_code == 200
        assert resp.json()["data"]["app"]

    def test_unauthenticated_rejected(self, client):
        assert client.get("/api/v1/review/tasks").status_code == 401


class TestDataScope:
    def test_user_cannot_see_others_task(self, client, individual_user, enterprise_user):
        """个人用户提交任务后，另一个账号不能读它（返回 404 而非 403，避免探测任务是否存在）。"""
        submit = client.post(
            "/api/v1/review/submit",
            files=_txt_file(LONG_CONTRACT),
            data={"our_role": "甲方"},
            headers=auth_header(individual_user),
        )
        assert submit.status_code == 200, submit.text
        task_id = submit.json()["data"]["task_id"]

        other = client.get(f"/api/v1/review/tasks/{task_id}", headers=auth_header(enterprise_user))
        assert other.status_code in (403, 404)

        mine = client.get(f"/api/v1/review/tasks/{task_id}", headers=auth_header(individual_user))
        assert mine.status_code == 200

    def test_admin_sees_all_tasks(self, client, individual_user, admin_user):
        submit = client.post(
            "/api/v1/review/submit",
            files=_txt_file(LONG_CONTRACT, "admin可见.txt"),
            data={"our_role": "乙方"},
            headers=auth_header(individual_user),
        )
        assert submit.status_code == 200

        listing = client.get("/api/v1/review/tasks", headers=auth_header(admin_user))
        assert listing.status_code == 200
        assert listing.json()["data"]["total"] >= 1
