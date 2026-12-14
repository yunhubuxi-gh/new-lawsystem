# -*- coding: utf-8 -*-
"""上传件生命周期清理测试（T1）。

只测 cleanup_task_source 的安全边界，不跑真实审查任务，
不碰真实 data/_upload 目录。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import text

from app.models.biz import BizReviewTask
from app.services.review_service import cleanup_task_source


def _make_task(db, tmp_path, status, with_file=True, user_id=1):
    src = tmp_path / "source.docx"
    if with_file:
        src.write_bytes(b"dummy")
    task = BizReviewTask(
        task_no="T-CLEAN-TEST",
        user_id=user_id,
        doc_name="source.docx",
        our_role="甲方",
        status=status,
        file_path=str(src) if with_file else None,
        file_hash="abc",
        created_at=datetime.now(),
    )
    db.add(task)
    db.commit()
    return task, src


def _uid(db):
    return db.execute(text("SELECT id FROM sys_user LIMIT 1")).scalar_one()


def test_success_task_source_removed(db, tmp_path, individual_user):
    task, src = _make_task(db, tmp_path, "SUCCESS", user_id=individual_user["user"]["id"])
    cleanup_task_source(db, task)
    assert not src.exists()
    assert task.file_path is None


def test_failed_task_source_removed(db, tmp_path, individual_user):
    task, src = _make_task(db, tmp_path, "FAILED", user_id=individual_user["user"]["id"])
    cleanup_task_source(db, task)
    assert not src.exists()
    assert task.file_path is None


def test_pending_task_source_kept(db, tmp_path, individual_user):
    task, src = _make_task(db, tmp_path, "PENDING", user_id=individual_user["user"]["id"])
    cleanup_task_source(db, task)
    assert src.exists()
    assert task.file_path == str(src)


def test_missing_file_no_error(db, tmp_path, individual_user):
    task, src = _make_task(db, tmp_path, "SUCCESS", with_file=False, user_id=individual_user["user"]["id"])
    src.write_bytes(b"x")
    src.unlink()  # 文件被外部删掉
    task.file_path = str(src)
    db.commit()
    cleanup_task_source(db, task)  # 不应抛异常
    assert task.file_path is None
