# -*- coding: utf-8 -*-
"""认证接口：注册 / 登录 / 刷新 / 登出 / 改密 / 当前用户。

安全约定：
- 登录失败统一返回「用户名或密码错误」，不区分是哪一项，防用户名枚举；
- 连续失败达到阈值后锁定一段时间，锁定期内即使密码正确也不放行；
- refresh token 一次性使用（刷新即轮换，旧令牌进黑名单）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import get_client_ip, get_current_user, get_user_agent
from app.core.exceptions import ConflictError, ForbiddenError, ParamError, UnauthorizedError
from app.core.response import ok
from app.core.security import (
    TOKEN_TYPE_REFRESH,
    blacklist_token,
    check_password_strength,
    clear_login_failure,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    is_login_locked,
    is_register_limited,
    record_login_failure,
    record_register_attempt,
    verify_password,
)
from app.db.session import get_db
from app.models.sys import ROLE_ENTERPRISE, ROLE_INDIVIDUAL, SysRole, SysUser, SysUserRole
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    TokenOut,
    UpdateProfileRequest,
    UserOut,
)
from app.services.audit import OP_LOGIN, OP_LOGOUT, OP_REGISTER, log_operation

router = APIRouter(prefix="/auth", tags=["认证"])


def _issue_tokens(user: SysUser) -> dict:
    access, access_exp = create_access_token(user.id, user.username, user.role_codes)
    refresh, refresh_exp = create_refresh_token(user.id)
    return {
        "access_token": access,
        "refresh_token": refresh,
        "token_type": "bearer",
        "expires_in": access_exp,
        "refresh_expires_in": refresh_exp,
        "user": UserOut.from_user(user),
    }


def _get_role(db: Session, role_code: str) -> SysRole:
    role = db.execute(select(SysRole).where(SysRole.role_code == role_code)).scalars().first()
    if role is None:
        # 迁移脚本若未跑，这里兜底建角色，避免注册直接不可用
        role = SysRole(role_code=role_code, role_name=role_code, description="系统初始化创建")
        db.add(role)
        db.commit()
        db.refresh(role)
    return role


@router.post("/register", summary="注册（个人 / 企业）", response_model=None)
def register(payload: RegisterRequest, request: Request, db: Session = Depends(get_db)) -> dict:
    client_ip = get_client_ip(request)
    if is_register_limited(client_ip):
        raise ForbiddenError("注册过于频繁，请稍后再试")
    reason = check_password_strength(payload.password)
    if reason:
        raise ParamError(reason)

    if payload.role == ROLE_ENTERPRISE and not (payload.company_name or "").strip():
        raise ParamError("企业用户注册必须填写企业名称")

    exists = db.execute(
        select(SysUser.id).where(SysUser.username == payload.username, SysUser.deleted_at.is_(None))
    ).scalar_one_or_none()
    if exists:
        raise ConflictError("该登录名已被注册")

    user = SysUser(
        username=payload.username,
        password_hash=hash_password(payload.password),
        real_name=payload.real_name,
        phone=payload.phone,
        email=payload.email,
        company_name=payload.company_name if payload.role == ROLE_ENTERPRISE else None,
        status=1,
    )
    db.add(user)
    db.flush()

    role = _get_role(db, payload.role if payload.role in (ROLE_ENTERPRISE, ROLE_INDIVIDUAL) else ROLE_INDIVIDUAL)
    db.add(SysUserRole(user_id=user.id, role_id=role.id))
    db.commit()
    db.refresh(user)

    log_operation(
        db,
        OP_REGISTER,
        user_id=user.id,
        target_type="user",
        target_id=user.id,
        detail=f"注册角色 {payload.role}",
        ip=client_ip,
        user_agent=get_user_agent(request),
    )
    record_register_attempt(client_ip)  # 只计成功注册，失败校验不消耗额度
    return ok(_issue_tokens(user), "注册成功")


@router.post("/login", summary="登录，返回双令牌与用户信息", response_model=None)
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)) -> dict:
    username = payload.username.strip()

    if is_login_locked(username):
        raise ForbiddenError(
            f"连续登录失败次数过多，账号已临时锁定 {settings.LOGIN_LOCK_MINUTES} 分钟"
        )

    user = db.execute(
        select(SysUser).where(SysUser.username == username, SysUser.deleted_at.is_(None))
    ).scalars().first()

    if user is None or not verify_password(payload.password, user.password_hash):
        record_login_failure(username)
        # 不区分用户不存在还是密码错误
        raise UnauthorizedError("用户名或密码错误")

    if user.status != 1:
        raise ForbiddenError("账号已被禁用，请联系管理员")

    clear_login_failure(username)
    user.last_login_at = datetime.now()
    db.commit()
    db.refresh(user)

    log_operation(
        db,
        OP_LOGIN,
        user_id=user.id,
        target_type="user",
        target_id=user.id,
        detail="登录成功",
        ip=get_client_ip(request),
        user_agent=get_user_agent(request),
    )
    return ok(_issue_tokens(user), "登录成功")


@router.post("/refresh", summary="用 refresh token 换取新令牌（旧 refresh 立即失效）", response_model=None)
def refresh_token(payload: RefreshRequest, db: Session = Depends(get_db)) -> dict:
    claims = decode_token(payload.refresh_token, expect_type=TOKEN_TYPE_REFRESH)
    blacklist_token(claims)  # 轮换：旧 refresh 一次性作废

    try:
        user_id = int(claims.get("sub", "0"))
    except (TypeError, ValueError) as e:
        raise UnauthorizedError("登录凭证无效") from e

    user = db.get(SysUser, user_id)
    if user is None or not user.is_active:
        raise UnauthorizedError("账号不存在或已被禁用")

    return ok(_issue_tokens(user), "令牌已刷新")


@router.post("/logout", summary="登出（把当前 access token 加入黑名单）", response_model=None)
def logout(
    request: Request,
    authorization: Optional[str] = Header(None),
    user: SysUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    token = (authorization or "").strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if token:
        try:
            claims = decode_token(token)
            blacklist_token(claims)
        except UnauthorizedError:
            pass  # 已过期/已失效的令牌，登出照常成功

    log_operation(
        db,
        OP_LOGOUT,
        user_id=user.id,
        target_type="user",
        target_id=user.id,
        detail="登出",
        ip=get_client_ip(request),
        user_agent=get_user_agent(request),
    )
    return ok(None, "已退出登录")


@router.put("/password", summary="修改密码", response_model=None)
def change_password(
    payload: ChangePasswordRequest,
    user: SysUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if not verify_password(payload.old_password, user.password_hash):
        raise UnauthorizedError("原密码不正确")
    if payload.old_password == payload.new_password:
        raise ParamError("新密码不能与原密码相同")

    reason = check_password_strength(payload.new_password)
    if reason:
        raise ParamError(reason)

    user.password_hash = hash_password(payload.new_password)
    db.commit()
    return ok(None, "密码已修改，请重新登录")


@router.get("/me", summary="获取当前登录用户", response_model=None)
def me(user: SysUser = Depends(get_current_user)) -> dict:
    return ok(UserOut.from_user(user))


@router.put("/profile", summary="修改个人资料", response_model=None)
def update_profile(
    payload: UpdateProfileRequest,
    user: SysUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    for field in ("real_name", "phone", "email", "company_name"):
        value = getattr(payload, field)
        if value is not None:
            setattr(user, field, value)
    db.commit()
    db.refresh(user)
    return ok(UserOut.from_user(user), "资料已更新")
