# -*- coding: utf-8 -*-
"""初始化基础数据：角色 + 管理员账号。

可重复执行（幂等）：
    cd backend && .venv/Scripts/python -m scripts.seed
"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import select  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.logging import get_logger, setup_logging  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.sys import ROLE_ADMIN, ROLE_ENTERPRISE, ROLE_INDIVIDUAL, SysRole, SysUser, SysUserRole  # noqa: E402

logger = get_logger(__name__)

DEFAULT_ROLES = [
    (ROLE_ADMIN, "管理员", "维护知识库、管理用户、查看全局运行数据"),
    (ROLE_ENTERPRISE, "企业用户", "批量审查、合规体检、多人协作、报告留档"),
    (ROLE_INDIVIDUAL, "个人用户", "单份合同审查、法律咨询、文书生成"),
]

DEFAULT_ADMIN_USERNAME = "admin"
DEFAULT_ADMIN_PASSWORD = "admin123456"


def seed() -> None:
    setup_logging()
    db = SessionLocal()
    try:
        for code, name, desc in DEFAULT_ROLES:
            role = db.execute(select(SysRole).where(SysRole.role_code == code)).scalars().first()
            if role is None:
                db.add(SysRole(role_code=code, role_name=name, description=desc))
                logger.info("创建角色 %s（%s）", code, name)
            elif role.role_name != name:
                role.role_name = name
                role.description = desc
        db.commit()

        admin = db.execute(
            select(SysUser).where(SysUser.username == DEFAULT_ADMIN_USERNAME)
        ).scalars().first()
        if admin is None:
            admin = SysUser(
                username=DEFAULT_ADMIN_USERNAME,
                password_hash=hash_password(DEFAULT_ADMIN_PASSWORD),
                real_name="系统管理员",
                status=1,
            )
            db.add(admin)
            db.flush()
            role = db.execute(select(SysRole).where(SysRole.role_code == ROLE_ADMIN)).scalars().one()
            db.add(SysUserRole(user_id=admin.id, role_id=role.id))
            db.commit()
            logger.warning(
                "已创建管理员账号 %s / %s —— 首次登录后请立即修改密码",
                DEFAULT_ADMIN_USERNAME,
                DEFAULT_ADMIN_PASSWORD,
            )
        else:
            logger.info("管理员账号已存在，跳过")

        logger.info("数据库：%s", "SQLite" if settings.is_sqlite else f"MySQL/{settings.DB_NAME}")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
