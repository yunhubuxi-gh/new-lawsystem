# -*- coding: utf-8 -*-
"""认证链路测试：注册 / 登录 / 令牌轮换 / 黑名单 / 密码强度 / 防枚举。"""
from __future__ import annotations

from tests.conftest import _register, auth_header


class TestRegister:
    def test_register_individual(self, client):
        data = _register(client, "newuser1", "INDIVIDUAL")
        assert data["user"]["username"] == "newuser1"
        assert "INDIVIDUAL" in data["user"]["roles"]
        assert data["access_token"] and data["refresh_token"]

    def test_register_enterprise_requires_company(self, client):
        resp = client.post(
            "/api/v1/auth/register",
            json={"username": "corp1", "password": "test123456", "role": "ENTERPRISE"},
        )
        assert resp.status_code == 400
        assert resp.json()["code"] == 40001
        assert "企业名称" in resp.json()["message"]

    def test_weak_password_rejected(self, client):
        resp = client.post(
            "/api/v1/auth/register",
            json={"username": "weakpwd", "password": "12345678", "role": "INDIVIDUAL"},
        )
        assert resp.status_code == 400
        assert "字母" in resp.json()["message"]

    def test_duplicate_username(self, client):
        _register(client, "dupuser", "INDIVIDUAL")
        resp = client.post(
            "/api/v1/auth/register",
            json={"username": "dupuser", "password": "test123456", "role": "INDIVIDUAL"},
        )
        assert resp.status_code == 409
        assert resp.json()["code"] == 40901


class TestLogin:
    def test_login_success(self, client):
        _register(client, "loginuser", "INDIVIDUAL")
        resp = client.post("/api/v1/auth/login", json={"username": "loginuser", "password": "test123456"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["code"] == 0
        assert body["data"]["token_type"] == "bearer"
        assert body["trace_id"]

    def test_wrong_password_message_is_ambiguous(self, client):
        """错误密码与不存在用户必须返回同一句话，防用户名枚举。"""
        _register(client, "enumuser", "INDIVIDUAL")
        r1 = client.post("/api/v1/auth/login", json={"username": "enumuser", "password": "wrong123456"})
        r2 = client.post("/api/v1/auth/login", json={"username": "no_such_user", "password": "wrong123456"})
        assert r1.status_code == r2.status_code == 401
        assert r1.json()["message"] == r2.json()["message"] == "用户名或密码错误"

    def test_me_requires_token(self, client):
        resp = client.get("/api/v1/auth/me")
        assert resp.status_code == 401
        assert resp.json()["code"] == 40101

    def test_me_with_token(self, client, individual_user):
        resp = client.get("/api/v1/auth/me", headers=auth_header(individual_user))
        assert resp.status_code == 200
        assert resp.json()["data"]["username"] == "alice"


class TestTokenLifecycle:
    def test_refresh_rotates_token(self, client, individual_user):
        old_refresh = individual_user["refresh_token"]
        resp = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
        assert resp.status_code == 200
        new_refresh = resp.json()["data"]["refresh_token"]
        assert new_refresh != old_refresh

        # 旧 refresh 已进黑名单，不能二次使用
        again = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
        assert again.status_code == 401

    def test_access_token_cannot_be_used_as_refresh(self, client, individual_user):
        resp = client.post(
            "/api/v1/auth/refresh", json={"refresh_token": individual_user["access_token"]}
        )
        assert resp.status_code == 401

    def test_logout_blacklists_access_token(self, client, individual_user):
        headers = auth_header(individual_user)
        assert client.get("/api/v1/auth/me", headers=headers).status_code == 200

        assert client.post("/api/v1/auth/logout", headers=headers).status_code == 200

        after = client.get("/api/v1/auth/me", headers=headers)
        assert after.status_code == 401
        assert "失效" in after.json()["message"]


class TestPassword:
    def test_change_password_and_relogin(self, client):
        _register(client, "pwduser", "INDIVIDUAL", password="old123456")
        login = client.post("/api/v1/auth/login", json={"username": "pwduser", "password": "old123456"})
        headers = auth_header(login.json()["data"])

        resp = client.put(
            "/api/v1/auth/password",
            json={"old_password": "old123456", "new_password": "new123456"},
            headers=headers,
        )
        assert resp.status_code == 200

        assert client.post("/api/v1/auth/login", json={"username": "pwduser", "password": "old123456"}).status_code == 401
        assert client.post("/api/v1/auth/login", json={"username": "pwduser", "password": "new123456"}).status_code == 200

    def test_wrong_old_password(self, client, individual_user):
        resp = client.put(
            "/api/v1/auth/password",
            json={"old_password": "not-the-password", "new_password": "new123456"},
            headers=auth_header(individual_user),
        )
        assert resp.status_code == 401
        assert "原密码" in resp.json()["message"]
