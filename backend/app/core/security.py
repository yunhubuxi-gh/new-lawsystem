# -*- coding: utf-8 -*-
"""密码哈希与 JWT 双令牌。

两个刻意的工程决定：
1. **不用 passlib，直接用 bcrypt**。passlib 1.7.4 与 bcrypt 4.1+ 存在 `__about__`
   属性缺失告警，官方长期未修；直接调用 bcrypt 的 hashpw/checkpw 更少一层依赖。
2. **refresh token 一次性使用**：刷新成功即把旧 refresh 的 jti 写入黑名单，
   被盗用的旧令牌无法二次换取（对应实施方案 4.2 节）。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import bcrypt
import jwt

from app.core.cache import get_cache
from app.core.config import settings
from app.core.exceptions import UnauthorizedError
from app.core.logging import get_logger

logger = get_logger(__name__)

TOKEN_TYPE_ACCESS = "access"
TOKEN_TYPE_REFRESH = "refresh"
_BLACKLIST_PREFIX = "jwt:blacklist:"


# ==================== 密码 ====================
def hash_password(plain: str) -> str:
    """bcrypt 哈希。rounds 由配置控制（默认 12）。"""
    if not plain:
        raise ValueError("密码不能为空")
    salt = bcrypt.gensalt(rounds=settings.BCRYPT_ROUNDS)
    return bcrypt.hashpw(plain.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """校验密码。任何异常都按不匹配处理，不向调用方暴露细节。"""
    if not plain or not hashed:
        return False
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


# ==================== JWT ====================
def _now() -> datetime:
    return datetime.now(timezone.utc)


def _encode(payload: dict) -> str:
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def create_access_token(user_id: int, username: str, roles: list[str]) -> tuple[str, int]:
    """签发 access token，返回 (token, 有效期秒数)。"""
    expires_in = settings.JWT_EXPIRE_MINUTES * 60
    payload = {
        "sub": str(user_id),
        "username": username,
        "roles": roles,
        "type": TOKEN_TYPE_ACCESS,
        "jti": uuid.uuid4().hex,
        "iat": int(_now().timestamp()),
        "exp": int((_now() + timedelta(seconds=expires_in)).timestamp()),
    }
    return _encode(payload), expires_in


def create_refresh_token(user_id: int) -> tuple[str, int]:
    expires_in = settings.REFRESH_EXPIRE_DAYS * 86400
    payload = {
        "sub": str(user_id),
        "type": TOKEN_TYPE_REFRESH,
        "jti": uuid.uuid4().hex,
        "iat": int(_now().timestamp()),
        "exp": int((_now() + timedelta(seconds=expires_in)).timestamp()),
    }
    return _encode(payload), expires_in


def decode_token(token: str, expect_type: str = TOKEN_TYPE_ACCESS) -> dict[str, Any]:
    """解析并校验令牌。失败一律抛 UnauthorizedError（不区分过期/伪造，防探测）。"""
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as e:
        raise UnauthorizedError("登录已过期，请重新登录") from e
    except jwt.InvalidTokenError as e:
        raise UnauthorizedError("登录凭证无效") from e

    if payload.get("type") != expect_type:
        raise UnauthorizedError("登录凭证类型不匹配")
    if is_blacklisted(payload.get("jti", "")):
        raise UnauthorizedError("登录凭证已失效")
    return payload


# ==================== 黑名单 ====================
def blacklist_token(payload: dict) -> None:
    """把令牌 jti 写入黑名单，TTL 设为剩余有效期（过期后自动清理，无需定时任务）。"""
    jti = payload.get("jti")
    exp = payload.get("exp")
    if not jti:
        return
    ttl = max(1, int(exp - _now().timestamp())) if exp else settings.JWT_EXPIRE_MINUTES * 60
    try:
        get_cache().set(_BLACKLIST_PREFIX + jti, "1", ttl=ttl)
    except Exception as e:  # noqa: BLE001 - 黑名单写失败不应阻断登出
        logger.warning("写入令牌黑名单失败：%s", e)


def is_blacklisted(jti: str) -> bool:
    if not jti:
        return False
    try:
        return get_cache().exists(_BLACKLIST_PREFIX + jti)
    except Exception:  # noqa: BLE001
        return False


# ==================== 登录失败计数 ====================
_FAIL_PREFIX = "login:fail:"


def record_login_failure(username: str) -> int:
    ttl = settings.LOGIN_LOCK_MINUTES * 60
    return get_cache().incr_with_ttl(_FAIL_PREFIX + username.lower(), ttl)


def is_login_locked(username: str) -> bool:
    value = get_cache().get(_FAIL_PREFIX + username.lower())
    try:
        return int(value or 0) >= settings.LOGIN_FAIL_LIMIT
    except (TypeError, ValueError):
        return False


def clear_login_failure(username: str) -> None:
    get_cache().delete(_FAIL_PREFIX + username.lower())


# ==================== 注册限流（按 IP） ====================
_REGISTER_PREFIX = "register:ip:"


def record_register_attempt(ip: str) -> int:
    """记录一次成功注册；返回当前窗口内计数。IP 为空时不计数（不影响正常用户）。"""
    if not ip:
        return 0
    ttl = settings.REGISTER_LIMIT_WINDOW_SEC
    return get_cache().incr_with_ttl(_REGISTER_PREFIX + ip, ttl)


def is_register_limited(ip: str) -> bool:
    """同一 IP 在窗口内成功注册数达上限时返回 True；上限为 0 表示关闭限流。"""
    limit = settings.REGISTER_LIMIT_PER_HOUR
    if limit <= 0 or not ip:
        return False
    try:
        value = get_cache().get(_REGISTER_PREFIX + ip)
        return int(value or 0) >= limit
    except (TypeError, ValueError):
        return False


# ==================== 密码强度 ====================
def check_password_strength(password: str) -> Optional[str]:
    """返回不满足的原因；满足则返回 None。"""
    if len(password) < 8:
        return "密码长度不得少于 8 位"
    if len(password) > 64:
        return "密码长度不得超过 64 位"
    has_letter = any(c.isalpha() for c in password)
    has_digit = any(c.isdigit() for c in password)
    if not (has_letter and has_digit):
        return "密码需同时包含字母与数字"
    return None
