# -*- coding: utf-8 -*-
"""咨询 / 文书 / 合规体检 / 统计接口（模式 B、C、D、E）。

对应《改造实施方案》S2 阶段：
    POST /consult/ask                 案情咨询或法条科普（同步返回）
    GET  /consult/records             我的咨询记录
    GET  /consult/records/{id}        单条咨询详情
    POST /draft/generate              生成文书初稿（同步返回）
    GET  /draft/docs                  我的文书草稿
    GET  /draft/docs/{id}             草稿详情
    GET  /draft/docs/{id}/export      导出 docx
    POST /compliance/check            合规体检
    GET  /compliance/reports          体检记录
    GET  /compliance/reports/{id}     体检详情
    GET  /stats/dashboard             工作台汇总

说明：B~E 四类为同步短任务（单次 20~60 秒），用 def 而非 async def，
由 FastAPI 丢到线程池执行，不阻塞事件循环；与模式 A 的异步任务队列区分开。
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.deps import PageParams, get_client_ip, get_current_user, get_user_agent
from app.core.response import ok, page
from app.db.session import get_db
from app.models.sys import SysUser
from app.schemas.assist import (
    ComplianceCheckIn,
    ComplianceOut,
    ConsultAskIn,
    ConsultOut,
    DraftGenerateIn,
    DraftOut,
)
from app.services import assist_service
from app.services.audit import log_operation

router = APIRouter(prefix="/assist", tags=["咨询与文书"])


# ==================== 咨询 ====================
@router.post("/consult/ask", summary="案情咨询 / 法条科普")
def consult_ask(
    payload: ConsultAskIn,
    request: Request,
    db: Session = Depends(get_db),
    user: SysUser = Depends(get_current_user),
) -> dict:
    result = assist_service.ask(
        db, user, question=payload.question, session_id=payload.session_id, mode=payload.mode
    )
    log_operation(
        db, "CONSULT_ASK", user_id=user.id, target_type="consult",
        target_id=result["id"], detail=f"模式{result['business_mode']}｜{payload.question[:40]}",
        ip=get_client_ip(request), user_agent=get_user_agent(request),
    )
    return ok(result)


@router.get("/consult/records", summary="我的咨询记录")
def consult_records(
    page_params: PageParams = Depends(),
    session_id: str | None = Query(None, max_length=36),
    db: Session = Depends(get_db),
    user: SysUser = Depends(get_current_user),
) -> dict:
    rows, total = assist_service.list_consults(
        db, user, page_params.page, page_params.page_size, session_id=session_id
    )
    items = [
        ConsultOut(
            id=r.id, session_id=r.session_id, question=r.question,
            answer=r.answer_json, domain=r.domain,
            business_mode=(r.answer_json or {}).get("data", {}).get("business_mode"),
            guard_status=(r.answer_json or {}).get("guard", {}).get("status"),
            created_at=str(r.created_at or ""),
        ).model_dump()
        for r in rows
    ]
    return ok(page(items, total, page_params.page, page_params.page_size))


@router.get("/consult/records/{record_id}", summary="咨询详情")
def consult_detail(
    record_id: int,
    db: Session = Depends(get_db),
    user: SysUser = Depends(get_current_user),
) -> dict:
    r = assist_service.get_consult(db, user, record_id)
    return ok({
        "id": r.id, "session_id": r.session_id, "question": r.question,
        "domain": r.domain, "answer": r.answer_json, "created_at": str(r.created_at or ""),
    })


# ==================== 文书 ====================
@router.post("/draft/generate", summary="生成法律文书初稿")
def draft_generate(
    payload: DraftGenerateIn,
    request: Request,
    db: Session = Depends(get_db),
    user: SysUser = Depends(get_current_user),
) -> dict:
    result = assist_service.generate_draft(
        db, user, doc_type=payload.doc_type, facts=payload.facts, title=payload.title
    )
    log_operation(
        db, "DRAFT_GENERATE", user_id=user.id, target_type="draft",
        target_id=result["id"], detail=f"{payload.doc_type}｜{result['title'][:40]}",
        ip=get_client_ip(request), user_agent=get_user_agent(request),
    )
    return ok(result)


@router.get("/draft/docs", summary="我的文书草稿")
def draft_list(
    page_params: PageParams = Depends(),
    doc_type: str | None = Query(None, max_length=50),
    db: Session = Depends(get_db),
    user: SysUser = Depends(get_current_user),
) -> dict:
    rows, total = assist_service.list_drafts(
        db, user, page_params.page, page_params.page_size, doc_type=doc_type
    )
    items = [
        DraftOut(
            id=r.id, doc_type=r.doc_type, title=r.title,
            body=(r.body or "")[:200], status=r.status, created_at=str(r.created_at or ""),
        ).model_dump()
        for r in rows
    ]
    return ok(page(items, total, page_params.page, page_params.page_size))


@router.get("/draft/docs/{doc_id}", summary="草稿详情")
def draft_detail(
    doc_id: int,
    db: Session = Depends(get_db),
    user: SysUser = Depends(get_current_user),
) -> dict:
    r = assist_service.get_draft(db, user, doc_id)
    return ok({
        "id": r.id, "doc_type": r.doc_type, "title": r.title, "body": r.body,
        "status": r.status, "created_at": str(r.created_at or ""),
    })


@router.get("/draft/docs/{doc_id}/export", summary="导出文书 docx")
def draft_export(
    doc_id: int,
    db: Session = Depends(get_db),
    user: SysUser = Depends(get_current_user),
) -> StreamingResponse:
    buf = assist_service.export_draft(db, user, doc_id)
    row = assist_service.get_draft(db, user, doc_id)
    filename = f"{row.doc_type}_{row.id}.docx"
    log_operation(db, "EXPORT", user_id=user.id, target_type="draft", target_id=doc_id,
                  detail=f"导出文书 {row.title}")
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


# ==================== 合规体检 ====================
@router.post("/compliance/check", summary="合规风险体检")
def compliance_check(
    payload: ComplianceCheckIn,
    request: Request,
    db: Session = Depends(get_db),
    user: SysUser = Depends(get_current_user),
) -> dict:
    result = assist_service.run_compliance(
        db, user, subject_type=payload.subject_type, industry=payload.industry,
        scale=payload.scale, answers=payload.answers,
    )
    log_operation(
        db, "COMPLIANCE_CHECK", user_id=user.id, target_type="compliance",
        target_id=result["id"], detail=f"得分{result['score']}",
        ip=get_client_ip(request), user_agent=get_user_agent(request),
    )
    return ok(result)


@router.get("/compliance/reports", summary="体检记录")
def compliance_list(
    page_params: PageParams = Depends(),
    db: Session = Depends(get_db),
    user: SysUser = Depends(get_current_user),
) -> dict:
    rows, total = assist_service.list_compliance(db, user, page_params.page, page_params.page_size)
    items = [
        ComplianceOut(
            id=r.id, subject_type=r.subject_type, industry=r.industry, scale=r.scale,
            score=r.score, summary=(r.checklist_json or {}).get("summary", ""),
            risk_items=(r.checklist_json or {}).get("risk_items", []),
            created_at=str(r.created_at or ""),
        ).model_dump()
        for r in rows
    ]
    return ok(page(items, total, page_params.page, page_params.page_size))


@router.get("/compliance/reports/{report_id}", summary="体检详情")
def compliance_detail(
    report_id: int,
    db: Session = Depends(get_db),
    user: SysUser = Depends(get_current_user),
) -> dict:
    r = assist_service.get_compliance(db, user, report_id)
    return ok({
        "id": r.id, "subject_type": r.subject_type, "industry": r.industry, "scale": r.scale,
        "score": r.score, "detail": r.checklist_json, "created_at": str(r.created_at or ""),
    })


# ==================== 统计 ====================
@router.get("/stats/dashboard", summary="工作台汇总")
def dashboard(
    db: Session = Depends(get_db),
    user: SysUser = Depends(get_current_user),
) -> dict:
    return ok(assist_service.user_dashboard(db, user))
