# -*- coding: utf-8 -*-
"""Alembic 迁移环境。

两个工程要点（答辩可直接讲）：
1. 连接串**不写在 alembic.ini**，而是从 app.core.config 读取——
   避免把数据库口令提交进版本库；
2. target_metadata 指向 app.db.base.Base.metadata，
   并在 app.models 中集中注册全部 16 张表，保证 autogenerate 不漏表。
"""
from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# 把 backend 目录放进 sys.path，保证能 import app
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
import app.models  # noqa: F401,E402  —— 注册全部模型

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# 用运行时配置覆盖 ini 中的占位连接串（% 需转义，避免 configparser 插值报错）
config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
