# -*- coding: utf-8 -*-
"""登录失败锁定行为测试（A2 补齐）。

业务代码零改动，只锁住 auth.py 已有的锁定行为，防止后续误改。
每个用例的缓存由 conftest 的 autouse fixture 自动 reset，
使用独立用户名，绝不触碰真实 admin 账号。
"""
from __future__ import annotations

from tests.conftest import _register

import app.core.security as security


def _fail(client, username: str):
    return client.post(
        "/api/v1/auth/login", json={"username": username, "password": "wrong123456"}
    )


def test_locked_after_five_failures_even_with_correct_password(client):
    """连续 5 次错误密码后，第 6 次即使用正确密码也被拒绝。"""
    name = "lock_user_1"
    _register(client, name, "INDIVIDUAL")
    for _ in range(5):
        assert _fail(client, name).status_code == 401

    resp = client.post(
        "/api/v1/auth/login", json={"username": name, "password": "test123456"}
    )
    assert resp.status_code == 403
    assert "锁定" in resp.json()["message"]


def test_lock_message_ambiguous_and_no_user_enumeration(client):
    """锁定后提示不区分用户是否存在；不存在用户同样能被计数。"""
    for _ in range(5):
        _fail(client, "no_such_account")

    resp = client.post(
        "/api/v1/auth/login", json={"username": "no_such_account", "password": "test123456"}
    )
    assert resp.status_code == 403
    assert "锁定" in resp.json()["message"]


def test_success_resets_failure_counter(client):
    """未达阈值时成功登录，失败计数被清零；再失败若干次仍可登录。"""
    name = "lock_user_3"
    _register(client, name, "INDIVIDUAL")
    for _ in range(4):
        assert _fail(client, name).status_code == 401
    ok_resp = client.post(
        "/api/v1/auth/login", json={"username": name, "password": "test123456"}
    )
    assert ok_resp.status_code == 200
    assert security.is_login_locked(name) is False

    # 清零后再错 4 次仍不该锁
    for _ in range(4):
        assert _fail(client, name).status_code == 401
    assert security.is_login_locked(name) is False


def test_lock_key_is_case_insensitive(client):
    """用户名大小写归一：Admin 与 admin 共享计数。"""
    name = "LockCase"
    _register(client, name, "INDIVIDUAL")
    for _ in range(3):
        assert _fail(client, name).status_code == 401
    for _ in range(2):
        assert _fail(client, name.lower()).status_code == 401

    assert security.is_login_locked("LOCKCASE") is True
    resp = client.post(
        "/api/v1/auth/login", json={"username": "lockcase", "password": "test123456"}
    )
    assert resp.status_code == 403
