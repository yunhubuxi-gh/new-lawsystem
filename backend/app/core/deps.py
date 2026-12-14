# -*- coding: utf-8 -*-
"""FastAPI 依赖注入：数据库会话、当前用户、角色校验、分页参数。

权限声明与业务逻辑分离：路由上以
    dependencies=[Depends(require_roles(ROLE_ADMIN))]
声明，审查代码时一眼能看出每个接口允许谁访问。
"""
from __future__ import annotations

from typing import Callable, Optional

from fastapi import Depends, Header, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import settings
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.security import TOKEN_TYPE_ACCESS, decode_token
from app.db.session import get_db
from app.models.sys import SysUser

# auto_error=False：令牌缺失时由我们自己抛业务异常，保证响应结构统一
_bearer = HTTPBearer(auto_error=False)


def get_client_ip(request: Request) -> str:
    """取真实客户端 IP（Nginx 会透传 X-Real-IP / X-Forwarded-For）。"""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    real_ip = request.headers.get("x-real-ip")
    if real_ip:
        return real_ip.strip()
    return request.client.host if request.client else ""


def get_user_agent(request: Request) -> str:
    return (request.headers.get("user-agent") or "")[:255]


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
    db: Session = Depends(get_db),
) -> SysUser:
    """解析 Bearer 令牌并加载当前用户。未登录/过期/被禁用一律 401。"""
    if credentials is None or not credentials.credentials:
        raise UnauthorizedError("请先登录")
    payload = decode_token(credentials.credentials, expect_type=TOKEN_TYPE_ACCESS)

    try:
        user_id = int(payload.get("sub", "0"))
    except (TypeError, ValueError) as e:
        raise UnauthorizedError("登录凭证无效") from e

    # 一次联表把用户与角色取回：角色关系是 selectin，用 db.get 会额外发一条查询，
    # 而鉴权发生在每个请求上，少一次往返直接体现在并发时的尾延迟。
    user = db.execute(
        select(SysUser).options(joinedload(SysUser.roles)).where(SysUser.id == user_id)
    ).unique().scalar_one_or_none()
    if user is None or user.deleted_at is not None:
        raise UnauthorizedError("账号不存在")
    if not user.is_active:
        raise UnauthorizedError("账号已被禁用，请联系管理员")
    return user


def get_optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
    db: Session = Depends(get_db),
) -> Optional[SysUser]:
    """可选登录：公开接口里想知道"是谁在访问"，但未登录也放行。"""
    if credentials is None or not credentials.credentials:
        return None
    try:
        return get_current_user(credentials=credentials, db=db)
    except UnauthorizedError:
        return None


def require_roles(*role_codes: str, allow_admin: bool = True) -> Callable:
    """角色校验依赖工厂。

    require_roles("ENTERPRISE") 表示允许 ENTERPRISE；allow_admin=True 时 ADMIN 一并放行
    （管理员具备全局运维权限，这是 RBAC 的常见约定）。
    """

    allowed = set(role_codes)
    if allow_admin:
        allowed.add("ADMIN")

    def _checker(user: SysUser = Depends(get_current_user)) -> SysUser:
        if not (set(user.role_codes) & allowed):
            raise ForbiddenError("当前角色无权访问该功能")
        return user

    return _checker


class PageParams:
    """统一分页参数。page 从 1 开始，page_size 上限 100，防止拉全表拖垮服务。"""

    def __init__(
        self,
        page: int = Query(1, ge=1, description="页码，从 1 开始"),
        page_size: int = Query(
            settings.DEFAULT_PAGE_SIZE, ge=1, le=settings.MAX_PAGE_SIZE, description="每页条数"
        ),
    ) -> None:
        self.page = page
        self.page_size = page_size

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size

    @property
    def limit(self) -> int:
        return self.page_size


def admin_token_ok(authorization: Optional[str] = Header(None)) -> bool:
    """兼容旧的单一管理员口令（KB_ADMIN_PASSWORD），用于过渡期脚本调用。

    新接口一律走 JWT + RBAC；本函数只服务于历史脚本与运维接口。
    """
    if not settings.KB_ADMIN_PASSWORD:
        return False
    token = (authorization or "").strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    return token == settings.KB_ADMIN_PASSWORD
