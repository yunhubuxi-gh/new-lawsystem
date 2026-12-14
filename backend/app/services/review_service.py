# -*- coding: utf-8 -*-
"""合同审查业务编排层。

职责边界：
- 本层只做「任务生命周期 + 结果落库 + 报告组装」，**不碰检索与判定算法**；
- 核心审查逻辑仍由 multi_agents.RouterAgent 执行（经 app.agents 兼容层调用），
  算法的任何调整都不应发生在本层。
"""
from __future__ import annotations

import hashlib
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, noload

from app.core.config import settings
from app.core.exceptions import BusinessRuleError, ForbiddenError, LLMError, NotFoundError
from app.core.logging import get_logger, set_trace_id
from app.db.session import SessionLocal
from app.models.biz import (
    TASK_FAILED,
    TASK_PENDING,
    TASK_RUNNING,
    TASK_SUCCESS,
    BizClauseRisk,
    BizReviewEvidence,
    BizReviewReport,
    BizReviewTask,
)
from app.models.kb import KbArticle, KbLaw
from app.models.sys import ROLE_ADMIN, SysUser
from app.services.article_resolver import ArticleResolver
from app.services.progress_hook import install_progress_hook, set_progress_callback

logger = get_logger(__name__)

# 与《改造实施方案》5.4 节一致：worker 并发设 2。
# 原因不是接口扛不住，而是本地嵌入模型推理占内存，并发过高会 OOM。
_executor = ThreadPoolExecutor(max_workers=settings.CELERY_WORKER_CONCURRENCY, thread_name_prefix="review-worker")

# 在跑的任务句柄：用于优雅停机与测试收尾时等待后台线程落地。
# 不收集的话，进程退出或测试清表时线程可能还在写库，出现
# 「UPDATE 匹配 0 行」的 StaleDataError。
_inflight: set[Future] = set()
_inflight_lock = threading.Lock()

install_progress_hook()

RISK_LEVEL_HIGH = "高风险"
RISK_LEVEL_MEDIUM = "中风险"
RISK_LEVEL_LOW = "低风险"


# ==================== 工具函数 ====================
def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def gen_task_no(db: Session) -> str:
    """生成业务编号 RV20261116001（按日流水）。并发冲突由调用方重试。"""
    today = date.today().strftime("%Y%m%d")
    prefix = f"RV{today}"
    count = db.execute(
        select(func.count()).select_from(BizReviewTask).where(BizReviewTask.task_no.like(f"{prefix}%"))
    ).scalar_one()
    return f"{prefix}{int(count) + 1:03d}"


def _coerce_decimal(value: Any) -> Optional[Decimal]:
    try:
        if value is None:
            return None
        return Decimal(str(round(float(value), 4)))
    except (TypeError, ValueError):
        return None


# ==================== 提交任务 ====================
def submit_task(
    db: Session,
    user: SysUser,
    doc_text: str,
    doc_name: str,
    our_role: str = "甲方",
    focus: str = "",
    doc_type: str = "",
    file_path: Optional[str] = None,
    file_hash: Optional[str] = None,
) -> BizReviewTask:
    """落库并投递异步任务，立即返回 task（对应方案 5.4 节的第 2 步）。"""
    if not doc_text or not doc_text.strip():
        raise BusinessRuleError("合同内容为空，无法提交审查")
    if len(doc_text) < 50:
        raise BusinessRuleError("合同内容过短（少于 50 字），请确认文件是否解析成功")

    # 幂等：同一用户 24 小时内提交过同样内容且已成功的任务，直接复用（不重复烧模型额度）
    if file_hash:
        existing = db.execute(
            select(BizReviewTask)
            .where(
                BizReviewTask.user_id == user.id,
                BizReviewTask.file_hash == file_hash,
                BizReviewTask.status == TASK_SUCCESS,
                BizReviewTask.deleted_at.is_(None),
                BizReviewTask.created_at >= datetime.now() - timedelta(hours=settings.REVIEW_CACHE_TTL_HOURS),
            )
            .order_by(BizReviewTask.id.desc())
        ).scalars().first()
        if existing is not None:
            logger.info("命中 24 小时内相同文件，复用任务 %s", existing.task_no)
            return existing

    task = BizReviewTask(
        task_no=gen_task_no(db),
        user_id=user.id,
        doc_name=doc_name[:255] if doc_name else "未命名合同",
        doc_type=doc_type or None,
        our_role=our_role,
        file_path=file_path,
        file_hash=file_hash,
        status=TASK_PENDING,
        progress=0,
        stage="排队中",
        trace_id=set_trace_id(),
    )
    db.add(task)
    try:
        db.commit()
    except IntegrityError:
        # 并发下 task_no 撞号：重新取号再来一次
        db.rollback()
        task.task_no = gen_task_no(db)
        db.add(task)
        db.commit()
    db.refresh(task)

    # 任务体不依赖请求会话：线程/worker 内自行开 Session
    dispatch_task(task.id, doc_text, our_role, focus)
    return task


def dispatch_task(task_id: int, doc_text: str, our_role: str, focus: str) -> Optional[Future]:
    """把任务交给执行后端：配了 broker 走 Celery，否则走进程内线程池。

    返回线程池的 Future；Celery 模式下返回 None（句柄在 broker 那边）。
    Celery 投递失败时**回退线程池**而不是把任务丢在半空——任务行已经落库，
    如果此时直接报错，用户会看到一个永远 PENDING 的任务，比慢几十秒更难解释。
    """
    if settings.CELERY_BROKER_URL:
        try:
            from app.tasks.review_tasks import run_review_task

            run_review_task.delay(task_id, doc_text, our_role, focus)
            logger.info("任务 %s 已投递到 Celery（broker=%s）", task_id, settings.CELERY_BROKER_URL)
            return None
        except Exception as e:  # noqa: BLE001
            logger.warning("Celery 投递失败（%s），回退进程内线程池", e)

    future = _executor.submit(run_task_entry, task_id, doc_text, our_role, focus)
    with _inflight_lock:
        _inflight.add(future)
    future.add_done_callback(_forget_future)
    return future


def _forget_future(future: Future) -> None:
    with _inflight_lock:
        _inflight.discard(future)


def drain_executor(timeout: float = 30.0) -> int:
    """等待已提交的审查任务全部结束，返回超时后仍在跑的数量。

    用途有两个：
    1. 优雅停机：进程退出前让后台线程把报告写完，不丢结论；
    2. 测试收尾：清表前确保没有线程还在写库。SQLite 下清空任务表后
       主键会从 1 重新分配，若上一用例的线程仍在跑，就会更新到新任务的
       行上，表现为 UPDATE 0 行的 StaleDataError。
    """
    with _inflight_lock:
        pending = list(_inflight)
    if not pending:
        return 0
    _, not_done = wait(pending, timeout=timeout)
    return len(not_done)


def _run_task_entry(task_id: int, doc_text: str, our_role: str, focus: str) -> None:
    """后台执行入口：独立会话 + 独立 trace_id。"""
    set_trace_id()
    started = time.perf_counter()
    db = SessionLocal()
    try:
        task = db.get(BizReviewTask, task_id)
        if task is None:
            logger.warning("任务 %s 不存在，跳过", task_id)
            return

        task.status = TASK_RUNNING
        task.progress = 5
        task.stage = "解析合同条款"
        db.commit()

        def _on_step(step_name: str, done_count: int) -> None:
            """埋点回调：把真实流水线阶段名写进任务表。"""
            try:
                progress = min(90, 10 + done_count * 8)
                task.progress = progress
                task.stage = step_name[:50]
                db.commit()
            except Exception:  # noqa: BLE001
                db.rollback()

        set_progress_callback(_on_step)

        from app.agents import RouterAgent
        from multi_agents.contract_review import ReviewBlockedError

        router = _get_router()
        out = router.dispatch(
            "请审查该合同风险",
            mode="A",
            doc_name=task.doc_name,
            doc_text=doc_text,
            our_role=our_role or "甲方",
            focus=focus or "",
        )

        set_progress_callback(None)

        if out.business_mode == "BLOCKED":
            _fail_task(db, task, (out.data or {}).get("reply", "输入被安全过滤拦截"))
            return

        # 下面三种情况都意味着「本次没有产出可信结论」，一律置失败。
        # 宁可失败，也不写一份空报告——这是本项目最核心的产品判断（见实施方案 5.3 节）。
        data = out.data or {}
        if data.get("review_error"):
            _fail_task(db, task, str(data["review_error"]))
            return
        if out.guard is None or not out.guard.passed:
            _fail_task(db, task, (out.guard.message if out.guard else None) or "审查未通过防幻觉校验")
            return
        if not data.get("clauses"):
            _fail_task(db, task, "模型未返回任何条款结论，本次审查无效，请重试")
            return

        task.progress = 95
        task.stage = "落库报告"
        db.commit()

        _persist_result(db, task, out)

        task.status = TASK_SUCCESS
        task.progress = 100
        task.stage = "已完成"
        task.elapsed_ms = int((time.perf_counter() - started) * 1000)
        task.finished_at = datetime.now()
        db.commit()
        logger.info("任务 %s 审查完成，耗时 %sms", task.task_no, task.elapsed_ms)
        cleanup_task_source(db, task)

    except Exception as e:  # noqa: BLE001 - 任务边界必须兜住一切异常
        db.rollback()
        try:
            from multi_agents.contract_review import ReviewBlockedError as _Blocked

            blocked_cls = _Blocked
        except Exception:  # noqa: BLE001
            blocked_cls = ()  # type: ignore[assignment]

        task = db.get(BizReviewTask, task_id)
        if task is not None:
            message = str(e) if isinstance(e, blocked_cls) or blocked_cls == () else "审查未通过校验"
            _fail_task(db, task, message)
        logger.exception("任务 %s 执行失败", task_id)
    finally:
        set_progress_callback(None)
        db.close()


def run_task_entry(task_id: int, doc_text: str, our_role: str, focus: str) -> None:
    """任务体公开入口。

    线程池和 Celery worker 都调这一个函数，保证两种部署方式跑的是同一份逻辑。
    """
    _run_task_entry(task_id, doc_text, our_role, focus)


def cleanup_task_source(db: Session, task: BizReviewTask) -> None:
    """任务进入终态后删除源上传件并清空 file_path。

    安全设计：
    - 只处理 SUCCESS / FAILED 终态，PENDING / RUNNING 一律不动；
    - 报告导出读数据库条款表、单条重审读前端传来的原文，均不依赖源文件；
    - 全程 try/except 吞异常，清理失败只记 warning，绝不影响审查结果；
    - file_hash 在提交时已算完，不随源文件删除而改变。
    """
    if task.status not in (TASK_SUCCESS, TASK_FAILED):
        return
    path = task.file_path
    if not path:
        return
    try:
        from app.services.upload_service import cleanup

        cleanup(Path(path))
        task.file_path = None
        db.commit()
        logger.info("任务 %s 源上传件已清理", task.task_no)
    except Exception as e:  # noqa: BLE001
        db.rollback()
        logger.warning("任务 %s 源上传件清理失败（不影响审查）：%s", task.task_no, e)


def _fail_task(db: Session, task: BizReviewTask, message: str) -> None:
    task.status = TASK_FAILED
    task.error_msg = (message or "审查失败，请稍后重试")[:500]
    task.stage = "失败"
    task.finished_at = datetime.now()
    db.commit()
    logger.warning("任务 %s 失败：%s", task.task_no, task.error_msg)
    cleanup_task_source(db, task)


# ==================== 结果落库 ====================
def _persist_result(db: Session, task: BizReviewTask, out) -> None:
    """把 FinalOutput 拆进 biz_review_report / biz_clause_risk / biz_review_evidence。"""
    data: Dict[str, Any] = out.data or {}
    guard = out.guard

    clauses: List[dict] = data.get("clauses") or []
    summary = data.get("risk_summary") or {}
    fairness = data.get("fairness") or {}

    if guard is None or guard.passed:
        guard_status = "REJECTED_RETRIED" if getattr(guard, "retried_count", 0) else "PASSED"
    else:
        guard_status = "DEGRADED"

    report = BizReviewReport(
        task_id=task.id,
        clause_count=int(summary.get("total") or len(clauses)),
        risk_high=int(summary.get("high") or 0),
        risk_medium=int(summary.get("medium") or 0),
        risk_low=int(summary.get("low") or 0),
        fairness_grade=(fairness.get("grade") or None),
        overall_summary=data.get("overall_summary") or "",
        report_json=out.model_dump(mode="json"),
        guard_status=guard_status,
        guard_retry_count=int(getattr(guard, "retried_count", 0) or 0),
    )
    db.add(report)
    db.flush()  # 拿到 report.id

    resolver = ArticleResolver(db)
    for item in clauses:
        clause = BizClauseRisk(
            report_id=report.id,
            clause_id=_truncate(item.get("clause_id"), 20),
            clause_text=item.get("clause_text") or "",
            risk_level=_truncate(item.get("risk_level"), 10),
            risk_type=_truncate(item.get("risk_type"), 50),
            stance=_truncate(item.get("stance"), 10),
            quoted_span=item.get("quoted_span") or "",
            position=_truncate(item.get("position"), 100),
            risk_interpretation=item.get("risk_interpretation") or "",
            suggestion=item.get("suggestion") or "",
            plain_explanation=item.get("plain_explanation") or "",
        )
        db.add(clause)
        db.flush()

        for ev in item.get("evidences") or []:
            article_id = resolver.resolve(ev.get("law_name", ""), ev.get("article_no", ""))
            if not article_id:
                # 模型只回传条文正文时，按原文反查兜底，否则证据会整条丢掉
                article_id = resolver.resolve_by_text(ev.get("text") or ev.get("content") or "")
            if not article_id:
                # 解析不到就不写引用关系：宁可少一条边，也不写脏外键
                continue
            db.add(
                BizReviewEvidence(
                    report_id=report.id,
                    clause_risk_id=clause.id,
                    article_id=article_id,
                    relevance_score=_coerce_decimal(ev.get("score")),
                    cited_in_text=1 if (ev.get("text") and ev.get("text") in (item.get("risk_interpretation") or "")) else 0,
                )
            )

    db.commit()


def _truncate(value: Any, length: int) -> Optional[str]:
    if value is None:
        return None
    return str(value)[:length]


# ==================== Router 单例 ====================
_router_singleton = None


def _get_router():
    """RouterAgent 单例：内部持有 RAG 索引与模型，重复构造会重复吃内存。"""
    global _router_singleton
    if _router_singleton is None:
        from app.agents import RouterAgent

        _router_singleton = RouterAgent()
        logger.info("RouterAgent 已初始化")
    return _router_singleton


def warmup() -> str:
    """启动预热：加载 RAG 索引，避免首个请求独自承担冷启动。失败不阻断启动。"""
    try:
        from app.rag import get_rag

        rag = get_rag()
        return f"{len(rag.chunks)} 条法条 / 后端={rag.vector_backend()}"
    except Exception as e:  # noqa: BLE001
        logger.warning("RAG 预热失败（首个请求会重试）：%s", e)
        return f"预热失败：{e}"


# ==================== 查询 ====================
def get_task_for_user(db: Session, task_id: int, user: SysUser) -> BizReviewTask:
    """取任务并做数据归属校验：非管理员只能看自己的任务。"""
    task = db.get(BizReviewTask, task_id)
    if task is None or task.deleted_at is not None:
        raise NotFoundError("审查任务不存在")
    if ROLE_ADMIN not in user.role_codes and task.user_id != user.id:
        raise ForbiddenError("无权访问该审查任务")
    return task


def _merge_evidences(
    raw_evs: Optional[List[Dict[str, Any]]], db_evs: Optional[List[Dict[str, Any]]]
) -> List[Dict[str, Any]]:
    """合并两路证据。

    数据库证据带 article_id / 法律名 / 条号，是「可溯源」的依据；
    原始快照带模型当时回传的条文文本。以库为准，未落库的原始证据追加在后，
    保证既不丢证据、也不伪造关联。
    """
    raw_evs = raw_evs or []
    db_evs = db_evs or []
    if not db_evs:
        return raw_evs

    out: List[Dict[str, Any]] = []
    covered = set()
    for e in db_evs:
        content = e.get("content") or ""
        if content:
            covered.add(content[:40])
        out.append(
            {
                "article_id": e.get("article_id"),
                "law_name": e.get("law_name"),
                "article_no": e.get("article_no"),
                "chapter": None,
                "text": content,
                "content": content,
                "score": e.get("relevance_score"),
                "cited_in_text": e.get("cited_in_text"),
            }
        )
    for r in raw_evs:
        if (r.get("text") or "")[:40] in covered:
            continue
        item = dict(r)
        item.setdefault("article_id", None)
        if item.get("score") is None and r.get("relevance_score") is not None:
            item["score"] = r["relevance_score"]
        out.append(item)
    return out


def build_report(db: Session, task: BizReviewTask) -> Dict[str, Any]:
    """组装前端报告页所需结构：快照 + 明细 + 证据。"""
    report = db.execute(
        select(BizReviewReport).where(BizReviewReport.task_id == task.id, BizReviewReport.deleted_at.is_(None))
    ).scalars().first()
    if report is None:
        raise NotFoundError("该任务尚未生成报告")

    clauses = db.execute(
        select(BizClauseRisk).where(BizClauseRisk.report_id == report.id).order_by(BizClauseRisk.id)
    ).scalars().all()

    # 一次性取全部证据，避免逐条查询
    evidences = db.execute(
        select(BizReviewEvidence).where(BizReviewEvidence.report_id == report.id)
    ).scalars().all()

    # 回填法条元数据：证据表只存 article_id，前端需要法律名与条号才展示得出来
    art_ids = {ev.article_id for ev in evidences if ev.article_id}
    art_map: Dict[int, KbArticle] = {}
    law_map: Dict[int, str] = {}
    if art_ids:
        arts = db.execute(select(KbArticle).where(KbArticle.id.in_(art_ids))).scalars().all()
        art_map = {a.id: a for a in arts}
        law_ids = {a.law_id for a in arts}
        if law_ids:
            law_map = {
                str(law.id): law.law_name
                for law in db.execute(select(KbLaw).where(KbLaw.id.in_(law_ids))).scalars().all()
            }

    ev_by_clause: Dict[int, List[Dict[str, Any]]] = {}
    for ev in evidences:
        art = art_map.get(ev.article_id) if ev.article_id else None
        ev_by_clause.setdefault(ev.clause_risk_id or 0, []).append(
            {
                "article_id": ev.article_id,
                "law_name": law_map.get(str(art.law_id)) if art else None,
                "article_no": art.article_no if art else None,
                "content": art.content if art else None,
                "relevance_score": float(ev.relevance_score) if ev.relevance_score is not None else None,
                "cited_in_text": bool(ev.cited_in_text),
            }
        )

    snapshot = report.report_json or {}
    raw_clauses = {c.get("clause_id"): c for c in (snapshot.get("data") or {}).get("clauses", [])}
    guard = (snapshot.get("guard") or {})

    clause_items = []
    for c in clauses:
        raw = raw_clauses.get(c.clause_id) or {}
        clause_items.append(
            {
                "id": c.id,
                "clause_id": c.clause_id,
                "clause_text": c.clause_text,
                "risk_level": c.risk_level,
                "risk_type": c.risk_type,
                "stance": c.stance,
                "quoted_span": c.quoted_span,
                "position": c.position,
                "risk_interpretation": c.risk_interpretation,
                "suggestion": c.suggestion,
                "plain_explanation": c.plain_explanation,
                "evidences": _merge_evidences(raw.get("evidences"), ev_by_clause.get(c.id)),
            }
        )

    return {
        "task": task,
        "clause_count": report.clause_count,
        "risk_high": report.risk_high,
        "risk_medium": report.risk_medium,
        "risk_low": report.risk_low,
        "fairness_grade": report.fairness_grade,
        "fairness_rationale": ((snapshot.get("data") or {}).get("fairness") or {}).get("rationale"),
        "overall_summary": report.overall_summary,
        "guard_status": report.guard_status,
        "guard_retry_count": report.guard_retry_count,
        "guard_message": guard.get("message"),
        "warnings": guard.get("warnings") or [],
        "disclaimer": snapshot.get("disclaimer") or settings.DISCLAIMER,
        "clauses": clause_items,
        "report": snapshot,
    }


def list_tasks(
    db: Session,
    user: SysUser,
    page: int,
    page_size: int,
    status: Optional[str] = None,
    keyword: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], int]:
    """任务列表。管理员看全部，其余角色只看本人的（数据可见范围随角色变化）。"""
    conditions = [BizReviewTask.deleted_at.is_(None)]
    if ROLE_ADMIN not in user.role_codes:
        conditions.append(BizReviewTask.user_id == user.id)
    if status:
        conditions.append(BizReviewTask.status == status)
    if keyword:
        conditions.append(BizReviewTask.doc_name.like(f"%{keyword}%"))

    # 一次往返同时拿到「本页数据」与「总数」：窗口函数在 LIMIT 之前求值，
    # 等价于原来那条独立 COUNT，但少一次数据库往返（原来 P95 高出一倍多）。
    # 页码越界时结果集为空、窗口计数拿不到，此时才回退单独统计，保证总数不丢。
    rows = db.execute(
        select(BizReviewTask, BizReviewReport, func.count().over().label("total_count"))
        # 列表不展示任务提交人，noload 掉模型上 lazy="joined" 的用户关系：
        # 省一次 JOIN，也避免它连带触发的角色 selectin 查询（每请求各一次）。
        .options(noload(BizReviewTask.user))
        .outerjoin(BizReviewReport, BizReviewReport.task_id == BizReviewTask.id)
        .where(*conditions)
        .order_by(BizReviewTask.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    if rows:
        total = rows[0][2]
    else:
        total = db.execute(select(func.count()).select_from(BizReviewTask).where(*conditions)).scalar_one()

    items = []
    for task, report, _ in rows:
        items.append(
            {
                "id": task.id,
                "task_no": task.task_no,
                "doc_name": task.doc_name,
                "doc_type": task.doc_type,
                "our_role": task.our_role,
                "status": task.status,
                "progress": task.progress,
                "stage": task.stage,
                "error_msg": task.error_msg,
                "elapsed_ms": task.elapsed_ms,
                "created_at": task.created_at,
                "finished_at": task.finished_at,
                "risk_high": report.risk_high if report else 0,
                "risk_medium": report.risk_medium if report else 0,
                "risk_low": report.risk_low if report else 0,
                "fairness_grade": report.fairness_grade if report else None,
                "overall_summary": report.overall_summary if report else None,
            }
        )
    return items, int(total)


def soft_delete_task(db: Session, task: BizReviewTask) -> None:
    task.deleted_at = datetime.now()
    db.commit()


def wait_for_task(task_id: int, timeout: float = 300.0) -> Optional[BizReviewTask]:
    """同步等待任务完成（仅测试与脚本使用，接口层不要调用）。

    注意：每次轮询都新开会话并及时关闭。若复用同一个会话一直挂着，
    SQLite 会因读事务长期不释放而把后台写线程锁死——这个坑在 MySQL 上不会暴露，
    但测试环境必须绕开，否则会出现"任务永远停在 RUNNING"的假象。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        db = SessionLocal()
        try:
            task = db.get(BizReviewTask, task_id)
            if task is not None and task.status in (TASK_SUCCESS, TASK_FAILED):
                db.expunge(task)
                return task
        finally:
            db.close()
        time.sleep(0.3)
    return None
