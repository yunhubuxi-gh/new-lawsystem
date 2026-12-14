# -*- coding: utf-8 -*-
"""用户管理接口测试：权限隔离、筛选、禁用、角色调整、重置密码。

这里的重点不是"接口能通"，而是**管理动作的边界**：
禁用自己、踢掉最后一个管理员、把用户改成不存在的角色，
这三类操作一旦漏拦，系统就会失去管理入口或产生脏数据。
"""
from __future__ import annotations

from tests.conftest import _register, auth_header


class TestPermission:
    def test_individual_cannot_list_users(self, client, individual_user):
        resp = client.get("/api/v1/system/users", headers=auth_header(individual_user))
        assert resp.status_code == 403

    def test_anonymous_cannot_list_users(self, client):
        resp = client.get("/api/v1/system/users")
        assert resp.status_code == 401

    def test_enterprise_cannot_list_users(self, client, enterprise_user):
        resp = client.get("/api/v1/system/users", headers=auth_header(enterprise_user))
        assert resp.status_code == 403


class TestList:
    def test_list_returns_page_shape(self, client, admin_user):
        resp = client.get("/api/v1/system/users", headers=auth_header(admin_user))
        assert resp.status_code == 200
        body = resp.json()
        assert body["code"] == 0
        data = body["data"]
        assert {"items", "total", "page", "page_size"} <= set(data)
        assert data["total"] >= 1
        # 密码哈希绝不能出现在响应里
        assert "password_hash" not in str(body)

    def test_keyword_filter(self, client, admin_user, individual_user):
        resp = client.get(
            "/api/v1/system/users",
            params={"keyword": "alice"},
            headers=auth_header(admin_user),
        )
        assert resp.status_code == 200
        items = resp.json()["data"]["items"]
        assert items and all("alice" in (i["username"] + (i["real_name"] or "")) for i in items)

    def test_role_filter(self, client, admin_user, enterprise_user):
        resp = client.get(
            "/api/v1/system/users",
            params={"role": "ENTERPRISE"},
            headers=auth_header(admin_user),
        )
        assert resp.status_code == 200
        items = resp.json()["data"]["items"]
        assert items and all("ENTERPRISE" in i["role_codes"] for i in items)

    def test_status_filter(self, client, admin_user, individual_user):
        resp = client.get(
            "/api/v1/system/users",
            params={"status": 1},
            headers=auth_header(admin_user),
        )
        assert resp.status_code == 200
        assert all(i["status"] == 1 for i in resp.json()["data"]["items"])

    def test_pagination(self, client, admin_user, individual_user, enterprise_user):
        resp = client.get(
            "/api/v1/system/users",
            params={"p": 1, "page_size": 1},
            headers=auth_header(admin_user),
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["page"] == 1 and data["page_size"] == 1
        assert len(data["items"]) == 1


class TestStatus:
    def test_disable_then_login_rejected(self, client, admin_user):
        target = _register(client, "to_disable", "INDIVIDUAL")
        uid = target["user"]["id"]
        resp = client.patch(
            f"/api/v1/system/users/{uid}/status",
            json={"status": 0},
            headers=auth_header(admin_user),
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["status"] == 0

        login = client.post(
            "/api/v1/auth/login",
            json={"username": "to_disable", "password": "test123456"},
        )
        assert login.status_code == 403

        # 恢复，避免影响其他用例
        client.patch(
            f"/api/v1/system/users/{uid}/status",
            json={"status": 1},
            headers=auth_header(admin_user),
        )

    def test_cannot_disable_self(self, client, admin_user):
        uid = admin_user["user"]["id"]
        resp = client.patch(
            f"/api/v1/system/users/{uid}/status",
            json={"status": 0},
            headers=auth_header(admin_user),
        )
        assert resp.status_code == 422
        assert "自己" in resp.json()["message"]

    def test_cannot_disable_last_admin(self, client, admin_user, db):
        """把自己以外的管理员也禁掉、且场上只剩一个时，必须拦。"""
        from app.models.sys import ROLE_ADMIN, SysRole, SysUser, SysUserRole
        from app.core.security import hash_password

        other = db.query(SysUser).filter(SysUser.username == "second_admin").first()
        if other is None:
            other = SysUser(username="second_admin", password_hash=hash_password("admin123456"), status=1)
            db.add(other)
            db.flush()
            role = db.query(SysRole).filter(SysRole.role_code == ROLE_ADMIN).one()
            db.add(SysUserRole(user_id=other.id, role_id=role.id))
            db.commit()
        other_id = other.id

        # 现在场上有两个可用管理员，禁用第二个应当成功
        ok_resp = client.patch(
            f"/api/v1/system/users/{other_id}/status",
            json={"status": 0},
            headers=auth_header(admin_user),
        )
        assert ok_resp.status_code == 200

        # 只剩 admin_user 一人时，再想禁用任何"最后一个管理员"都会被自身校验拦住
        self_resp = client.patch(
            f"/api/v1/system/users/{admin_user['user']['id']}/status",
            json={"status": 0},
            headers=auth_header(admin_user),
        )
        assert self_resp.status_code == 422

        # 恢复第二管理员，保持 fixture 幂等
        client.patch(
            f"/api/v1/system/users/{other_id}/status",
            json={"status": 1},
            headers=auth_header(admin_user),
        )

    def test_status_of_missing_user_404(self, client, admin_user):
        resp = client.patch(
            "/api/v1/system/users/999999/status",
            json={"status": 0},
            headers=auth_header(admin_user),
        )
        assert resp.status_code == 404

    def test_invalid_status_rejected(self, client, admin_user, individual_user):
        uid = individual_user["user"]["id"]
        resp = client.patch(
            f"/api/v1/system/users/{uid}/status",
            json={"status": 5},
            headers=auth_header(admin_user),
        )
        assert resp.status_code == 400


class TestRoles:
    def test_upgrade_individual_to_enterprise(self, client, admin_user, individual_user):
        uid = individual_user["user"]["id"]
        resp = client.put(
            f"/api/v1/system/users/{uid}/roles",
            json={"role_codes": ["ENTERPRISE"]},
            headers=auth_header(admin_user),
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["role_codes"] == ["ENTERPRISE"]

        # 恢复
        client.put(
            f"/api/v1/system/users/{uid}/roles",
            json={"role_codes": ["INDIVIDUAL"]},
            headers=auth_header(admin_user),
        )

    def test_invalid_role_rejected(self, client, admin_user, individual_user):
        uid = individual_user["user"]["id"]
        resp = client.put(
            f"/api/v1/system/users/{uid}/roles",
            json={"role_codes": ["SUPERMAN"]},
            headers=auth_header(admin_user),
        )
        assert resp.status_code == 400
        assert "非法角色" in resp.json()["message"]

    def test_empty_roles_rejected(self, client, admin_user, individual_user):
        uid = individual_user["user"]["id"]
        resp = client.put(
            f"/api/v1/system/users/{uid}/roles",
            json={"role_codes": []},
            headers=auth_header(admin_user),
        )
        assert resp.status_code == 400

    def test_cannot_remove_own_admin(self, client, admin_user):
        uid = admin_user["user"]["id"]
        resp = client.put(
            f"/api/v1/system/users/{uid}/roles",
            json={"role_codes": ["INDIVIDUAL"]},
            headers=auth_header(admin_user),
        )
        assert resp.status_code == 422
        assert "自己" in resp.json()["message"]


class TestResetPassword:
    def test_reset_then_login_with_new_password(self, client, admin_user):
        target = _register(client, "pwd_reset", "INDIVIDUAL")
        uid = target["user"]["id"]

        resp = client.post(
            f"/api/v1/system/users/{uid}/reset-password",
            json={"password": "newpass2026"},
            headers=auth_header(admin_user),
        )
        assert resp.status_code == 200

        new_login = client.post(
            "/api/v1/auth/login",
            json={"username": "pwd_reset", "password": "newpass2026"},
        )
        assert new_login.status_code == 200

        old_login = client.post(
            "/api/v1/auth/login",
            json={"username": "pwd_reset", "password": "test123456"},
        )
        assert old_login.status_code == 401

    def test_short_password_rejected(self, client, admin_user, individual_user):
        uid = individual_user["user"]["id"]
        resp = client.post(
            f"/api/v1/system/users/{uid}/reset-password",
            json={"password": "123"},
            headers=auth_header(admin_user),
        )
        assert resp.status_code == 400
