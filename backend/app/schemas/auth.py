# -*- coding: utf-8 -*-
"""认证与用户相关 Pydantic 模型。"""
from __future__ import annotations

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

RegisterRole = Literal["INDIVIDUAL", "ENTERPRISE"]


class RegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=50, description="登录名，3-50 位")
    password: str = Field(..., min_length=8, max_length=64, description="密码，至少 8 位且含字母与数字")
    real_name: Optional[str] = Field(None, max_length=50, description="姓名")
    phone: Optional[str] = Field(None, max_length=20, description="手机号")
    email: Optional[str] = Field(None, max_length=100, description="邮箱")
    role: RegisterRole = Field("INDIVIDUAL", description="注册角色：个人用户 / 企业用户")
    company_name: Optional[str] = Field(None, max_length=100, description="企业名称，企业用户必填")

    @field_validator("username")
    @classmethod
    def _username_pattern(cls, v: str) -> str:
        v = v.strip()
        if not v.replace("_", "").isalnum():
            raise ValueError("登录名只能包含字母、数字与下划线")
        return v

    @field_validator("email")
    @classmethod
    def _email_basic(cls, v: Optional[str]) -> Optional[str]:
        if v and ("@" not in v or "." not in v.split("@")[-1]):
            raise ValueError("邮箱格式不正确")
        return v


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=50)
    password: str = Field(..., min_length=1, max_length=64)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(..., min_length=10)


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(..., min_length=1, max_length=64)
    new_password: str = Field(..., min_length=8, max_length=64)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    real_name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    company_name: Optional[str] = None
    status: int = 1
    last_login_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    roles: List[str] = Field(default_factory=list, description="角色编码列表")

    @classmethod
    def from_user(cls, user) -> "UserOut":
        return cls(
            id=user.id,
            username=user.username,
            real_name=user.real_name,
            phone=user.phone,
            email=user.email,
            company_name=user.company_name,
            status=user.status,
            last_login_at=user.last_login_at,
            created_at=user.created_at,
            roles=user.role_codes,
        )


class TokenOut(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = Field(..., description="access token 有效期（秒）")
    refresh_expires_in: int = Field(..., description="refresh token 有效期（秒）")
    user: UserOut


class LoginResult(TokenOut):
    """登录返回：令牌 + 用户信息。"""


class UpdateProfileRequest(BaseModel):
    real_name: Optional[str] = Field(None, max_length=50)
    phone: Optional[str] = Field(None, max_length=20)
    email: Optional[str] = Field(None, max_length=100)
    company_name: Optional[str] = Field(None, max_length=100)


class UserStatusUpdateRequest(BaseModel):
    status: Literal[0, 1] = Field(..., description="1 启用 / 0 禁用")


class UserRoleUpdateRequest(BaseModel):
    roles: List[Literal["ADMIN", "ENTERPRISE", "INDIVIDUAL"]] = Field(..., min_length=1)
