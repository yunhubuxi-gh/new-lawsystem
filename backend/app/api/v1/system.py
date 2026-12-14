# -*- coding: utf-8 -*-
"""系统接口：健康检查、运行信息、性能诊断、用户管理。

健康检查是答辩现场最有用的一个接口：一条命令就能说明
「数据库通、缓存通、向量库通、知识库有多少条」，比口头描述可靠。
"""
from __future__ import annotations

import platform
import sys
import time
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.core.cache import get_cache, redis_available
from app.core.config import settings
from app.core.deps import PageParams, require_roles
from app.core.exceptions import BusinessRuleError, NotFoundError, ParamError
from app.core.response import ok
from app.core.response import page as page_data
from app.core.security import hash_password
from app.db.session import check_db_connection, get_db
from app.models.biz import BizReviewTask
from app.models.sys import (
    ROLE_ADMIN,
    ROLE_ENTERPRISE,
    ROLE_INDIVIDUAL,
    SysRole,
    SysUser,
    SysUserRole,
)

router = APIRouter(prefix="/system", tags=["系统"])

VALID_ROLES = (ROLE_ADMIN, ROLE_ENTERPRISE, ROLE_INDIVIDUAL)

_STARTED_AT = time.time()


@router.get("/health", summary="健康检查（公开）", response_model=None)
def health() -> dict:
    db_ok, db_msg = check_db_connection()
    rag_info = {}
    try:
        from app.rag import get_rag

        rag = get_rag()
        rag_info = {
            "ok": True,
            "chunks": len(rag.chunks),
            "vector_backend": rag.vector_backend(),
            "embedder_backend": getattr(rag.embedder, "backend", "?"),
            "embedding_model": settings.EMBEDDING_MODEL,
        }
    except Exception as e:  # noqa: BLE001
        rag_info = {"ok": False, "error": str(e)}

    healthy = db_ok and rag_info.get("ok", False)
    return ok(
        {
            "status": "ok" if healthy else "degraded",
            "uptime_seconds": int(time.time() - _STARTED_AT),
            "components": {
                "database": {"ok": db_ok, "detail": db_msg},
                "cache": {"ok": True, "backend": get_cache().name, "redis": redis_available()},
                "vector_store": rag_info,
                "llm": {"configured": bool(settings.LLM_API_KEY), "model": settings.LLM_MODEL},
            },
            "version": settings.APP_VERSION,
        }
    )


@router.get("/info", summary="运行环境信息", response_model=None)
def info(_: SysUser = Depends(require_roles(ROLE_ADMIN))) -> dict:
    return ok(
        {
            "app": settings.APP_NAME,
            "version": settings.APP_VERSION,
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "debug": settings.DEBUG,
            "database": "sqlite" if settings.is_sqlite else "mysql",
            "cache": get_cache().name,
        }
    )


@router.get("/perf", summary="最近一次审查的分环节耗时诊断", response_model=None)
def perf_last(_: SysUser = Depends(require_roles(ROLE_ADMIN))) -> dict:
    """复用原有 performance 模块的诊断结果，作为「系统可观测性」的体现。"""
    try:
        from multi_agents import performance as perf_mod

        return ok(perf_mod.last_analysis())
    except Exception as e:  # noqa: BLE001
        return ok(None, f"暂无诊断数据：{e}")


# --------------------------------------------------------------------------- #
# 用户管理（仅管理员）
# --------------------------------------------------------------------------- #
class RoleUpdateIn(BaseModel):
    role_codes: list[str] = Field(..., min_length=1, description="至少保留一个角色")


class StatusUpdateIn(BaseModel):
    status: int = Field(..., ge=0, le=1, description="1 正常 / 0 禁用")


class PasswordResetIn(BaseModel):
    password: str = Field(..., min_length=6, max_length=64, description="新的登录密码")


def _user_brief(user: SysUser, task_count: int = 0) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "real_name": user.real_name,
        "phone": user.phone,
        "email": user.email,
        "company_name": user.company_name,
        "status": user.status,
        "role_codes": user.role_codes,
        "last_login_at": user.last_login_at.isoformat(sep=" ", timespec="seconds") if user.last_login_at else None,
        "created_at": user.created_at.isoformat(sep=" ", timespec="seconds") if user.created_at else None,
        "task_count": task_count,
    }


def _count_admins(db: Session) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(SysUser)
            .where(
                SysUser.deleted_at.is_(None),
                SysUser.status == 1,
                SysUser.roles.any(SysRole.role_code == ROLE_ADMIN),
            )
        )
        or 0
    )


@router.get("/users", summary="用户列表（管理员）", response_model=None)
def list_users(
    keyword: Optional[str] = Query(None, description="用户名/姓名/企业名/手机号模糊匹配"),
    role: Optional[str] = Query(None, description="ADMIN / ENTERPRISE / INDIVIDUAL"),
    status: Optional[int] = Query(None, ge=0, le=1, description="1 正常 / 0 禁用"),
    p: PageParams = Depends(),
    _: SysUser = Depends(require_roles(ROLE_ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    conds = [SysUser.deleted_at.is_(None)]
    if keyword:
        kw = keyword.strip()
        conds.append(
            or_(
                SysUser.username.like(f"%{kw}%"),
                SysUser.real_name.like(f"%{kw}%"),
                SysUser.company_name.like(f"%{kw}%"),
                SysUser.phone.like(f"%{kw}%"),
            )
        )
    if status is not None:
        conds.append(SysUser.status == status)
    if role:
        conds.append(SysUser.roles.any(SysRole.role_code == role))

    total = db.scalar(select(func.count()).select_from(SysUser).where(*conds)) or 0
    rows = db.scalars(
        select(SysUser).where(*conds).order_by(SysUser.id.desc()).offset(p.offset).limit(p.limit)
    ).all()

    # 一次聚合出本页用户的审查任务数，避免逐个用户查一次（N+1）
    ids = [u.id for u in rows]
    counts: dict[int, int] = {}
    if ids:
        counts = dict(
            db.execute(
                select(BizReviewTask.user_id, func.count())
                .where(BizReviewTask.user_id.in_(ids), BizReviewTask.deleted_at.is_(None))
                .group_by(BizReviewTask.user_id)
            ).all()
        )

    return ok(page_data([_user_brief(u, counts.get(u.id, 0)) for u in rows], total, p.page, p.page_size))


@router.patch("/users/{user_id}/status", summary="启用 / 禁用用户（管理员）", response_model=None)
def update_user_status(
    user_id: int,
    body: StatusUpdateIn,
    admin: SysUser = Depends(require_roles(ROLE_ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    user = db.get(SysUser, user_id)
    if user is None or user.deleted_at is not None:
        raise NotFoundError("用户不存在")
    if user.id == admin.id:
        raise BusinessRuleError("不能修改自己的启用状态，请用其他管理员账号操作")
    # 禁用最后一个可用管理员会让系统失去管理入口，直接拦掉
    if body.status == 0 and ROLE_ADMIN in user.role_codes and _count_admins(db) <= 1:
        raise BusinessRuleError("这是最后一个可用的管理员账号，禁用后无人能管理系统")

    user.status = body.status
    db.commit()
    return ok({"id": user.id, "status": user.status}, "已启用" if body.status == 1 else "已禁用")


@router.put("/users/{user_id}/roles", summary="调整用户角色（管理员）", response_model=None)
def update_user_roles(
    user_id: int,
    body: RoleUpdateIn,
    admin: SysUser = Depends(require_roles(ROLE_ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    wanted = list(dict.fromkeys(body.role_codes))
    invalid = [r for r in wanted if r not in VALID_ROLES]
    if invalid:
        raise ParamError(f"非法角色：{', '.join(invalid)}")

    user = db.get(SysUser, user_id)
    if user is None or user.deleted_at is not None:
        raise NotFoundError("用户不存在")
    if user.id == admin.id and ROLE_ADMIN not in wanted:
        raise BusinessRuleError("不能移除自己的管理员角色")
    if ROLE_ADMIN in user.role_codes and ROLE_ADMIN not in wanted and _count_admins(db) <= 1:
        raise BusinessRuleError("这是最后一个管理员，移除后无人能管理系统")

    roles = db.scalars(select(SysRole).where(SysRole.role_code.in_(wanted))).all()
    if len(roles) != len(wanted):
        raise ParamError("角色表缺少对应记录，请先初始化 sys_role")

    db.execute(delete(SysUserRole).where(SysUserRole.user_id == user.id))
    for r in roles:
        db.add(SysUserRole(user_id=user.id, role_id=r.id))
    db.commit()
    db.refresh(user)
    return ok({"id": user.id, "role_codes": user.role_codes}, "角色已更新")


@router.post("/users/{user_id}/reset-password", summary="重置用户密码（管理员）", response_model=None)
def reset_user_password(
    user_id: int,
    body: PasswordResetIn,
    _: SysUser = Depends(require_roles(ROLE_ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    user = db.get(SysUser, user_id)
    if user is None or user.deleted_at is not None:
        raise NotFoundError("用户不存在")
    user.password_hash = hash_password(body.password)
    db.commit()
    return ok({"id": user.id}, "密码已重置，请通知用户尽快修改")
