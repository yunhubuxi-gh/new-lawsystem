# -*- coding: utf-8 -*-
"""咨询 / 文书 / 合规体检业务层（模式 B、C、D、E）。

设计要点：
1. 三种业务共用 RouterAgent 单例，不重复构造（构造一次即加载 RAG 索引，重复会吃内存）。
2. 与合同审查（模式 A）的区别：A 是异步长任务、结果落四张表；B~E 是同步短任务、
   结果落各自一张表，失败不落半成品。
3. 模型未配置或调用失败时**不产出任何内容的占位结果**，直接抛 BusinessRuleError，
   避免"看起来成功、实际没依据"的假报告。
4. 合规得分是本系统自定义的扣分制（高 15 / 中 8 / 低 3），不是法定评级，
   须在接口响应与论文中同时说明。
"""
from __future__ import annotations

import io
import threading
import uuid
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import BusinessRuleError, NotFoundError
from app.core.logging import get_logger
from app.models.biz import BizComplianceReport, BizConsultRecord, BizDraftDoc
from app.models.sys import ROLE_ADMIN, SysUser
from app.services import review_service

logger = get_logger(__name__)

# 单实例串行：RouterAgent 内部持有 LLM 客户端与 RAG 索引，并发调用会互相污染
# stream_callback / 性能埋点的上下文，故在此加锁。毕设场景并发 < 5，串行不影响体验。
_router_lock = threading.Lock()

# 合规得分扣分权重（自定义规则，非国家标准）
SEVERITY_PENALTY = {"高": 15, "中": 8, "低": 3}

DRAFT_STATUS_DRAFT = "DRAFT"
DRAFT_STATUS_FINAL = "FINAL"


# ==================== 通用调用 ====================
def _invoke(mode: str, user_input: str, **kwargs: Any) -> Tuple[Dict[str, Any], Dict[str, Any], str]:
    """调用 RouterAgent 指定模式，返回 (数据, guard 结果, 免责声明)。

    Args:
        mode: B/C/D/E 之一；auto 时传空串交给路由判断。
        user_input: 送模型的自然语言输入。
        kwargs: 透传给 dispatch，如 doc_type / subject_type / doc_text。
    """
    router = review_service._get_router()
    try:
        with _router_lock:
            out = router.dispatch(user_input, mode=mode or None, **kwargs)
    except Exception as e:  # noqa: BLE001
        logger.exception("模式 %s 调用失败", mode)
        raise BusinessRuleError(f"模型调用失败：{e}") from e

    data = out.data if isinstance(out.data, dict) else {}
    guard = out.guard.model_dump() if hasattr(out.guard, "model_dump") else (out.guard or {})

    if out.business_mode == "BLOCKED":
        raise BusinessRuleError(data.get("reply") or "输入触发安全过滤，已拒绝处理")

    # 模型未配置时原链路会返回 review_error，不能当成正常结果
    if data.get("review_error"):
        raise BusinessRuleError(str(data["review_error"]))

    return data, guard, out.disclaimer or settings.DISCLAIMER


def _guard_summary(guard: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "status": "PASSED" if guard.get("passed") else "REJECTED",
        "retry_count": guard.get("retried_count", 0),
        "message": guard.get("message", ""),
        "rejected": guard.get("rejected_items") or guard.get("rejected") or [],
    }


# ==================== 模式 B / E：咨询 ====================
def ask(
    db: Session,
    user: SysUser,
    question: str,
    session_id: Optional[str] = None,
    mode: str = "auto",
) -> Dict[str, Any]:
    """案情咨询 / 法条科普。同步返回结论并落 biz_consult_record。"""
    forced = "" if mode.upper() == "AUTO" else mode.upper()
    data, guard, disclaimer = _invoke(forced, question)

    # 多轮追问沿用同一 session_id；首次提问生成一个
    sid = session_id or str(uuid.uuid4())
    record = BizConsultRecord(
        user_id=user.id,
        session_id=sid,
        question=question,
        answer_json={"data": data, "guard": _guard_summary(guard), "disclaimer": disclaimer},
        domain=data.get("domain") or None,
    )
    db.add(record)
    db.commit()
    db.refresh(record)

    payload = _guard_summary(guard)
    return {
        "id": record.id,
        "session_id": sid,
        "business_mode": data.get("business_mode") or forced or "auto",
        "question": question,
        "answer": data,
        "guard_status": payload["status"],
        "guard_message": payload["message"],
        "guard_retry_count": payload["retry_count"],
        "warnings": [i.get("reason", "") for i in payload["rejected"] if isinstance(i, dict)],
        "disclaimer": disclaimer,
    }


def list_consults(db: Session, user: SysUser, page_no: int, page_size: int,
                  session_id: Optional[str] = None) -> Tuple[List[BizConsultRecord], int]:
    q = db.query(BizConsultRecord).filter(BizConsultRecord.user_id == user.id)
    if session_id:
        q = q.filter(BizConsultRecord.session_id == session_id)
    total = q.count()
    rows = (q.order_by(BizConsultRecord.id.desc())
            .offset((page_no - 1) * page_size).limit(page_size).all())
    return rows, total


def get_consult(db: Session, user: SysUser, record_id: int) -> BizConsultRecord:
    row = db.get(BizConsultRecord, record_id)
    if not row or row.user_id != user.id:
        raise NotFoundError("咨询记录不存在")
    return row


# ==================== 模式 C：文书生成 ====================
def generate_draft(
    db: Session,
    user: SysUser,
    doc_type: str,
    facts: str,
    title: Optional[str] = None,
) -> Dict[str, Any]:
    """生成法律文书初稿并落 biz_draft_doc（状态 DRAFT）。"""
    prompt = f"请生成一份{doc_type}。案情要素如下：{facts}"
    data, guard, disclaimer = _invoke("C", prompt, doc_type=doc_type)

    if not (data.get("body") or "").strip():
        # 走到这里说明 Guard 程序通道驳回后降级为无结论答复（因为引用了检索池外的法条编号）。
        # 不改动原有 Guard 逻辑，只在编排层补一次强约束重试：明确禁止自行添加法条编号。
        constraint = (
            "\n\n【硬性约束】只能引用上面【证据】中已出现的法条，不得自行添加任何法条编号；"
            "没有证据支撑的条款在 note 中写明“需律师确认”，正文照常起草。"
        )
        logger.info("文书模式 Guard 驳回，追加约束重试一次")
        data, guard, disclaimer = _invoke("C", prompt + constraint, doc_type=doc_type)

    body = (data.get("body") or "").strip()
    if not body:
        raise BusinessRuleError(
            "本次文书生成未通过法条校验（模型引用了检索池外的法条），未落库。请补充案情要素后重试。"
        )

    # 原有链路在模型不可用时会给出“离线演示模式”占位正文，绝不能当正式草稿入库
    if "离线演示模式" in body:
        raise BusinessRuleError("模型未返回有效文书内容（当前为离线占位），请检查大模型配置后重试")

    doc = BizDraftDoc(
        user_id=user.id,
        doc_type=data.get("doc_type") or doc_type,
        title=title or data.get("title") or f"{doc_type}（草稿）",
        body=body,
        status=DRAFT_STATUS_DRAFT,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    payload = _guard_summary(guard)
    return {
        "id": doc.id,
        "doc_type": doc.doc_type,
        "title": doc.title,
        "body": doc.body,
        "status": doc.status,
        "clause_notes": data.get("clause_notes") or [],
        "fill_hints": data.get("fill_hints") or [],
        "guard_status": payload["status"],
        "guard_message": payload["message"],
        "warnings": [i.get("reason", "") for i in payload["rejected"] if isinstance(i, dict)],
        "disclaimer": disclaimer,
    }


# 注意：is_deleted 是 SoftDeleteMixin 的 Python property（基于 deleted_at），不是数据库列，
# 写进 filter() 会退化成 WHERE false 使查询恒为空。SQL 条件必须用 deleted_at.is_(None)。
def list_drafts(db: Session, user: SysUser, page_no: int, page_size: int,
                doc_type: Optional[str] = None) -> Tuple[List[BizDraftDoc], int]:
    q = db.query(BizDraftDoc).filter(
        BizDraftDoc.user_id == user.id, BizDraftDoc.deleted_at.is_(None)
    )
    if doc_type:
        q = q.filter(BizDraftDoc.doc_type == doc_type)
    total = q.count()
    rows = (q.order_by(BizDraftDoc.id.desc())
            .offset((page_no - 1) * page_size).limit(page_size).all())
    return rows, total


def get_draft(db: Session, user: SysUser, doc_id: int) -> BizDraftDoc:
    row = db.get(BizDraftDoc, doc_id)
    if not row or row.is_deleted or row.user_id != user.id:
        raise NotFoundError("文书草稿不存在")
    return row


def export_draft(db: Session, user: SysUser, doc_id: int) -> io.BytesIO:
    """导出 docx。正文按行拆段，宋体小四、1.5 倍行距、首行缩进 2 字符。"""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    row = get_draft(db, user, doc_id)
    doc = Document()
    head = doc.add_paragraph()
    head.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = head.add_run(row.title or row.doc_type)
    run.bold = True
    run.font.size = Pt(16)
    run.font.name = "黑体"

    for line in (row.body or "").splitlines():
        text = line.strip()
        p = doc.add_paragraph()
        p.paragraph_format.first_line_indent = Pt(24)
        p.paragraph_format.line_spacing = 1.5
        p.paragraph_format.space_before = Pt(0)
        r = p.add_run(text)
        r.font.size = Pt(12)
        r.font.name = "宋体"

    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    row.exported_path = f"export/doc_{row.id}.docx"
    db.commit()
    return buf


# ==================== 模式 D：合规体检 ====================
def _score_from_items(items: List[Dict[str, Any]]) -> int:
    """扣分制合规得分：100 分起扣，高 15 / 中 8 / 低 3，下限 0。"""
    score = 100
    for it in items:
        score -= SEVERITY_PENALTY.get(str(it.get("severity") or "中"), 8)
    return max(score, 0)


def run_compliance(
    db: Session,
    user: SysUser,
    subject_type: str,
    industry: Optional[str],
    scale: Optional[str],
    answers: Dict[str, Any],
) -> Dict[str, Any]:
    """合规体检。answers 拼成自然语言交给模式 D，结果落 biz_compliance_report。"""
    parts = [f"主体类型：{'企业' if subject_type == 'enterprise' else '个人'}"]
    if industry:
        parts.append(f"所属行业：{industry}")
    if scale:
        parts.append(f"规模：{scale}")
    if answers:
        detail = "；".join(f"{k}：{v}" for k, v in answers.items())
        parts.append(f"现状说明：{detail}")
    parts.append("请做合规风险体检，指出风险点并给出整改建议。")
    prompt = "\n".join(parts)

    data, guard, disclaimer = _invoke("D", prompt, subject_type=subject_type)
    items = data.get("risk_items") or []
    score = _score_from_items(items)

    report = BizComplianceReport(
        user_id=user.id,
        subject_type="enterprise" if subject_type == "enterprise" else "个人",
        industry=industry,
        scale=scale,
        checklist_json={
            "answers": answers,
            "risk_items": items,
            "summary": data.get("summary", ""),
            "guard": _guard_summary(guard),
            "disclaimer": disclaimer,
        },
        score=score,
    )
    db.add(report)
    db.commit()
    db.refresh(report)

    payload = _guard_summary(guard)
    return {
        "id": report.id,
        "subject_type": report.subject_type,
        "industry": report.industry,
        "scale": report.scale,
        "score": score,
        "score_rule": "100 分扣分制：高 15 / 中 8 / 低 3（本系统自定义，非法定评级）",
        "summary": data.get("summary", ""),
        "risk_items": items,
        "guard_status": payload["status"],
        "warnings": [i.get("reason", "") for i in payload["rejected"] if isinstance(i, dict)],
        "disclaimer": disclaimer,
    }


def list_compliance(db: Session, user: SysUser, page_no: int, page_size: int
                    ) -> Tuple[List[BizComplianceReport], int]:
    q = db.query(BizComplianceReport).filter(
        BizComplianceReport.user_id == user.id, BizComplianceReport.deleted_at.is_(None)
    )
    total = q.count()
    rows = (q.order_by(BizComplianceReport.id.desc())
            .offset((page_no - 1) * page_size).limit(page_size).all())
    return rows, total


def get_compliance(db: Session, user: SysUser, report_id: int) -> BizComplianceReport:
    row = db.get(BizComplianceReport, report_id)
    if not row or row.is_deleted or row.user_id != user.id:
        raise NotFoundError("合规报告不存在")
    return row


# ==================== 统计（工作台用） ====================
def user_dashboard(db: Session, user: SysUser) -> Dict[str, Any]:
    """个人工作台汇总：各业务数量 + 最近记录，一次查询返回。"""
    from app.models.biz import BizReviewTask

    def _count(model, *conds) -> int:
        return db.query(func.count(model.id)).filter(*conds).scalar() or 0

    # 统一用元组：单条件也必须包成元组，否则 *conds 会按 SQL 表达式迭代而报错
    my_tasks = (BizReviewTask.user_id == user.id,)
    my_drafts = (BizDraftDoc.user_id == user.id, BizDraftDoc.deleted_at.is_(None))
    my_consults = (BizConsultRecord.user_id == user.id,)

    recent_tasks = (db.query(BizReviewTask).filter(*my_tasks)
                    .order_by(BizReviewTask.id.desc()).limit(5).all())
    recent_drafts = (db.query(BizDraftDoc).filter(*my_drafts)
                     .order_by(BizDraftDoc.id.desc()).limit(5).all())

    return {
        "review_total": _count(BizReviewTask, *my_tasks),
        "review_success": _count(BizReviewTask, *my_tasks, BizReviewTask.status == "SUCCESS"),
        "consult_total": _count(BizConsultRecord, *my_consults),
        "draft_total": _count(BizDraftDoc, *my_drafts),
        "compliance_total": _count(
            BizComplianceReport, BizComplianceReport.user_id == user.id,
            BizComplianceReport.deleted_at.is_(None),
        ),
        "recent_tasks": [
            # 风险等级存放在 biz_review_report，任务表本身没有该列；
            # 列表页点击详情时再由报告接口取，避免这里的 N+1 查询。
            {"id": t.id, "task_no": t.task_no, "doc_name": t.doc_name,
             "status": t.status, "progress": t.progress, "created_at": str(t.created_at or "")}
            for t in recent_tasks
        ],
        "recent_drafts": [
            {"id": d.id, "title": d.title, "doc_type": d.doc_type,
             "status": d.status, "created_at": str(d.created_at or "")}
            for d in recent_drafts
        ],
    }
