# -*- coding: utf-8 -*-
"""注册限流测试（T2）。

验证按 IP 的成功注册计数：达到上限后拒绝、IP 间独立、不影响登录、
上限设为 0 可关闭。缓存由 conftest 的 autouse fixture 逐用例 reset。
"""
from __future__ import annotations

import app.core.config as core_config
import app.core.security as security


def _reg(client, name, ip):
    return client.post(
        "/api/v1/auth/register",
        json={"username": name, "password": "test123456", "role": "INDIVIDUAL"},
        headers={"X-Forwarded-For": ip},
    )


def test_blocked_after_limit_reached(client, monkeypatch):
    monkeypatch.setattr(core_config.settings, "REGISTER_LIMIT_PER_HOUR", 3)
    for i in range(3):
        assert _reg(client, f"rate_a_{i}", "10.0.0.1").status_code == 200

    resp = _reg(client, "rate_a_over", "10.0.0.1")
    assert resp.status_code == 403
    assert "频繁" in resp.json()["message"]


def test_different_ips_have_independent_counters(client, monkeypatch):
    monkeypatch.setattr(core_config.settings, "REGISTER_LIMIT_PER_HOUR", 1)
    assert _reg(client, "rate_b_1", "10.0.0.2").status_code == 200
    assert _reg(client, "rate_b_2", "10.0.0.2").status_code == 403
    # 另一个 IP 不受影响
    assert _reg(client, "rate_b_3", "10.0.0.3").status_code == 200


def test_limited_ip_can_still_login(client, monkeypatch):
    monkeypatch.setattr(core_config.settings, "REGISTER_LIMIT_PER_HOUR", 1)
    assert _reg(client, "rate_c_1", "10.0.0.4").status_code == 200
    assert _reg(client, "rate_c_2", "10.0.0.4").status_code == 403

    login = client.post(
        "/api/v1/auth/login", json={"username": "rate_c_1", "password": "test123456"}
    )
    assert login.status_code == 200


def test_limit_zero_disables(client, monkeypatch):
    monkeypatch.setattr(core_config.settings, "REGISTER_LIMIT_PER_HOUR", 0)
    for i in range(3):
        assert _reg(client, f"rate_d_{i}", "10.0.0.5").status_code == 200
    assert security.is_register_limited("10.0.0.5") is False
