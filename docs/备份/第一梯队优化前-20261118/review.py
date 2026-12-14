# -*- coding: utf-8 -*-
"""合同审查接口（review 模块）。

与《改造实施方案》5.2 节的对应关系：
    POST /review/submit          提交单份合同审查（异步）
    POST /review/batch           批量提交（企业 / 管理员）
    GET  /review/tasks           任务列表，支持状态筛选与分页
    GET  /review/tasks/{id}      任务状态与进度
    GET  /review/tasks/{id}/report  完整报告
    POST /review/clauses/{id}/recheck  单条条款重审
    GET  /review/tasks/{id}/export     导出 docx 报告
    DELETE /review/tasks/{id}    软删除任务
"""
from __future__ import annotations

import io
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.deps import PageParams, get_client_ip, get_current_user, require_roles, get_user_agent
from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.logging import get_logger
from app.core.response import ok, page
from app.db.session import get_db
from app.models.biz import BizClauseRisk, BizReviewReport, TASK_SUCCESS, BizReviewTask
from app.models.sys import ROLE_ENTERPRISE, SysUser
from app.schemas.review import TaskOut, TaskProgressOut
from app.services import review_service
from app.services.audit import OP_EXPORT, OP_REVIEW_DELETE, OP_REVIEW_SUBMIT, log_operation
from app.services.upload_service import cleanup, save_upload

logger = get_logger(__name__)
router = APIRouter(prefix="/review", tags=["合同审查"])


def _parse_upload(file: UploadFile, user: SysUser) -> tuple[str, Path]:
    """保存并解析上传文件，返回 (正文文本, 落盘路径)。"""
    from app.parsers import parse_document

    path = save_upload(file, user.id)
    try:
        text = parse_document(str(path))
    except Exception as e:  # noqa: BLE001
        cleanup(path)
        raise BusinessRuleError(f"文档解析失败：{e}") from e

    if not text or not text.strip():
        cleanup(path)
        raise BusinessRuleError("文档解析结果为空，请确认文件内容")
    return text, path


@router.post("/submit", summary="提交单份合同审查（异步，立即返回 task_id）", response_model=None)
def submit_review(
    request: Request,
    file: Optional[UploadFile] = File(None, description="合同文件 docx/pdf/txt"),
    text: str = Form("", description="或直接粘贴合同正文"),
    our_role: str = Form("甲方", description="我方立场：甲方/乙方"),
    focus: str = Form("", description="重点关注点，逗号分隔"),
    doc_type: str = Form("", description="合同类型，留空由系统识别"),
    doc_name: str = Form("", description="合同名称，粘贴文本时使用"),
    user: SysUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    file_path: Optional[Path] = None
    file_hash: Optional[str] = None

    if file is not None:
        doc_text, file_path = _parse_upload(file, user)
        file_hash = review_service.sha256_file(str(file_path))
        name = file.filename or "未命名合同"
    else:
        doc_text = text or ""
        name = doc_name or "粘贴文本"

    if our_role not in ("甲方", "乙方"):
        raise BusinessRuleError("我方立场只能是甲方或乙方")

    task = review_service.submit_task(
        db,
        user,
        doc_text=doc_text,
        doc_name=name,
        our_role=our_role,
        focus=focus,
        doc_type=doc_type,
        file_path=str(file_path) if file_path else None,
        file_hash=file_hash,
    )

    log_operation(
        db,
        OP_REVIEW_SUBMIT,
        user_id=user.id,
        target_type="review_task",
        target_id=task.id,
        detail=f"提交审查 {task.task_no} · {task.doc_name}",
        ip=get_client_ip(request),
        user_agent=get_user_agent(request),
    )
    return ok(
        {
            "task_id": task.id,
            "task_no": task.task_no,
            "status": task.status,
            "message": "任务已提交，请轮询 GET /review/tasks/{id} 获取进度",
        },
        "提交成功",
    )


@router.post("/batch", summary="批量提交（企业 / 管理员）", response_model=None)
def submit_batch(
    files: List[UploadFile] = File(..., description="多份合同文件"),
    our_role: str = Form("甲方"),
    focus: str = Form(""),
    user: SysUser = Depends(require_roles(ROLE_ENTERPRISE)),
    db: Session = Depends(get_db),
) -> dict:
    if not files:
        raise BusinessRuleError("请至少上传一份合同")
    if len(files) > 20:
        raise BusinessRuleError("单批最多 20 份，请分批提交")

    tasks, errors = [], []
    for f in files:
        try:
            doc_text, file_path = _parse_upload(f, user)
            task = review_service.submit_task(
                db,
                user,
                doc_text=doc_text,
                doc_name=f.filename or "未命名合同",
                our_role=our_role,
                focus=focus,
                file_path=str(file_path),
                file_hash=review_service.sha256_file(str(file_path)),
            )
            tasks.append({"task_id": task.id, "task_no": task.task_no, "status": task.status})
        except Exception as e:  # noqa: BLE001 - 单份失败不影响整批
            errors.append({"doc_name": f.filename or "未命名", "error": str(e)})
            logger.warning("批量提交单份失败：%s", e)

    return ok(
        {
            "submitted": len(tasks),
            "failed": len(errors),
            "tasks": tasks,
            "errors": errors,
        },
        f"已提交 {len(tasks)} 份，失败 {len(errors)} 份",
    )


@router.get("/tasks", summary="任务列表（按角色过滤）", response_model=None)
def list_tasks(
    status: Optional[str] = Query(None, description="PENDING/RUNNING/SUCCESS/FAILED"),
    keyword: Optional[str] = Query(None, description="按合同名称模糊搜索"),
    page_params: PageParams = Depends(),
    user: SysUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    items, total = review_service.list_tasks(
        db, user, page_params.page, page_params.page_size, status=status, keyword=keyword
    )
    return ok(page(items, total, page_params.page, page_params.page_size))


@router.get("/tasks/{task_id}", summary="任务状态与进度", response_model=None)
def get_task(
    task_id: int,
    user: SysUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    task = review_service.get_task_for_user(db, task_id, user)
    return ok(TaskOut.model_validate(task).model_dump(mode="json"))


@router.get("/tasks/{task_id}/report", summary="获取完整审查报告", response_model=None)
def get_report(
    task_id: int,
    user: SysUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    task = review_service.get_task_for_user(db, task_id, user)
    if task.status != TASK_SUCCESS:
        raise BusinessRuleError(f"任务尚未完成（当前状态：{task.status}）")
    report = review_service.build_report(db, task)
    report["task"] = TaskOut.model_validate(report["task"]).model_dump(mode="json")
    return ok(report)


@router.post("/clauses/{clause_id}/recheck", summary="单条条款重审", response_model=None)
def recheck_clause(
    clause_id: int,
    fragment: str = Form(..., description="需要重审的条款原文"),
    our_role: str = Form("甲方"),
    focus: str = Form(""),
    user: SysUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """对单条条款走一次完整「检索→判定→Guard」流程，返回该条款的新结论。

    说明：重审不覆盖原报告，避免历史报告被事后改写——原报告是留痕材料。
    """
    clause = db.get(BizClauseRisk, clause_id)
    if clause is None:
        raise NotFoundError("条款不存在")
    report = db.get(BizReviewReport, clause.report_id)
    task = db.get(BizReviewTask, report.task_id) if report else None
    if task is None:
        raise NotFoundError("条款所属任务不存在")
    if user.role_codes and "ADMIN" not in user.role_codes and task.user_id != user.id:
        raise NotFoundError("条款不存在")

    from app.agents import RouterAgent
    from multi_agents.contract_review import ReviewBlockedError

    router_agent = review_service._get_router()  # noqa: SLF001 - 同包内复用单例
    try:
        out = router_agent.dispatch(
            f"请单独重新审查以下合同片段：{fragment}",
            mode="A",
            doc_name=f"{task.doc_name}（条款重审）",
            doc_text=fragment,
            our_role=our_role or "甲方",
            focus=focus or "",
        )
    except ReviewBlockedError as e:
        raise BusinessRuleError(str(e)) from e

    data = out.data or {}
    clauses = data.get("clauses") or []
    return ok(
        {
            "clause_id": clause_id,
            "guard_passed": out.guard.passed if out.guard else None,
            "guard_message": out.guard.message if out.guard else None,
            "result": clauses[0] if clauses else None,
        },
        "重审完成",
    )


@router.get("/tasks/{task_id}/export", summary="导出 docx 审查报告")
def export_report(
    task_id: int,
    user: SysUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    task = review_service.get_task_for_user(db, task_id, user)
    if task.status != TASK_SUCCESS:
        raise BusinessRuleError("任务尚未完成，无法导出")

    report = review_service.build_report(db, task)
    buffer = _build_docx(task, report)

    log_operation(db, OP_EXPORT, user_id=user.id, target_type="review_task", target_id=task.id,
                  detail=f"导出报告 {task.task_no}")
    filename = f"{task.task_no}_{task.doc_name.rsplit('.', 1)[0]}_审查报告.docx"
    # HTTP 头只能承载 latin-1，中文文件名必须按 RFC 5987 做 percent-encoding
    encoded = quote(filename, safe="")
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f"attachment; filename=\"report.docx\"; filename*=UTF-8''{encoded}"
        },
    )


def _build_docx(task: BizReviewTask, report: dict) -> io.BytesIO:
    """生成审查报告 docx。排版朴素但结构完整，便于导师/律师直接阅读。"""
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.add_heading("合同智能审查报告", level=0)

    doc.add_paragraph(f"任务编号：{task.task_no}")
    doc.add_paragraph(f"合同名称：{task.doc_name}")
    doc.add_paragraph(f"我方立场：{task.our_role or '-'}")
    doc.add_paragraph(f"审查时间：{(task.finished_at or task.created_at).strftime('%Y-%m-%d %H:%M')}")
    doc.add_paragraph(f"公平性等级：{report.get('fairness_grade') or '-'}")
    doc.add_paragraph(
        f"风险统计：高 {report.get('risk_high', 0)} / 中 {report.get('risk_medium', 0)} / 低 {report.get('risk_low', 0)}"
    )

    doc.add_heading("一、总体结论", level=1)
    doc.add_paragraph(report.get("overall_summary") or "（无）")

    doc.add_heading("二、条款风险明细", level=1)
    for idx, clause in enumerate(report.get("clauses") or [], start=1):
        level = clause.get("risk_level") or "-"
        doc.add_heading(f"{idx}. 第 {clause.get('clause_id') or '?'} 条（{level}）", level=2)
        if clause.get("clause_text"):
            doc.add_paragraph(f"【条款原文】{clause['clause_text']}")
        if clause.get("risk_interpretation"):
            doc.add_paragraph(f"【风险解读】{clause['risk_interpretation']}")
        if clause.get("suggestion"):
            doc.add_paragraph(f"【修改建议】{clause['suggestion']}")
        if clause.get("plain_explanation"):
            doc.add_paragraph(f"【通俗解释】{clause['plain_explanation']}")
        for ev in clause.get("evidences") or []:
            law_name = ev.get("law_name") or ""
            article_no = ev.get("article_no") or ""
            if law_name or article_no:
                doc.add_paragraph(f"【依据】{law_name}{article_no}", style=None)

    doc.add_heading("三、免责声明", level=1)
    para = doc.add_paragraph(report.get("disclaimer") or settings.DISCLAIMER)
    para.runs[0].font.size = Pt(9)

    buffer = io.BytesIO()
    doc.save(buffer)
    buffer.seek(0)
    return buffer


@router.delete("/tasks/{task_id}", summary="删除任务（软删除）", response_model=None)
def delete_task(
    task_id: int,
    request: Request,
    user: SysUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    task = review_service.get_task_for_user(db, task_id, user)
    review_service.soft_delete_task(db, task)
    log_operation(db, OP_REVIEW_DELETE, user_id=user.id, target_type="review_task", target_id=task_id,
                  detail=f"删除任务 {task.task_no}", ip=get_client_ip(request))
    return ok(None, "已删除")
