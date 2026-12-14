# -*- coding: utf-8 -*-
"""数据库引擎与会话。

- 生产：MySQL 8.0（InnoDB / utf8mb4），连接池 pool_size=10, max_overflow=20；
- 测试：SQLite 内存库（DATABASE_URL=sqlite+pysqlite:///:memory: 或临时文件），
  保证 pytest 不依赖本机 MySQL。
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


def _build_engine() -> Engine:
    url = settings.database_url
    if url.startswith("sqlite"):
        # SQLite 不支持连接池参数；StaticPool 让内存库在多次连接间共享
        from sqlalchemy.pool import StaticPool

        connect_args = {"check_same_thread": False}
        engine = create_engine(
            url,
            echo=settings.DB_ECHO,
            connect_args=connect_args,
            poolclass=StaticPool if ":memory:" in url else None,
            future=True,
        )
    else:
        engine = create_engine(
            url,
            echo=settings.DB_ECHO,
            pool_pre_ping=True,
            pool_size=settings.DB_POOL_SIZE,
            max_overflow=settings.DB_MAX_OVERFLOW,
            pool_recycle=settings.DB_POOL_RECYCLE,
            future=True,
        )
    return engine


engine: Engine = _build_engine()

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False, future=True)


@event.listens_for(Engine, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record):  # noqa: ANN001, ARG001
    """SQLite 专用连接参数。

    1. 打开外键约束（默认关闭，会导致级联/约束测试失真）；
    2. 开 WAL：读不阻塞写，避免"轮询查询把后台写线程锁死"——这是 SQLite 最典型的坑；
    3. busy_timeout：写冲突时最多等 5 秒再报错，而不是立刻失败。
    """
    module = type(dbapi_connection).__module__
    if "sqlite" in module:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖：每请求一个会话，请求结束自动关闭。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    """事务上下文（脚本、Celery 任务、后台线程用）。"""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def check_db_connection() -> tuple[bool, str]:
    """健康检查用：探测数据库连通性。"""
    from sqlalchemy import text as sql_text

    try:
        with engine.connect() as conn:
            conn.execute(sql_text("SELECT 1"))
        return True, "ok"
    except Exception as e:  # noqa: BLE001
        return False, str(e)
