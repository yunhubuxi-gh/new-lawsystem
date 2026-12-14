# -*- coding: utf-8 -*-
"""知识库管理接口：法律列表/详情、法条列表/详情、混合检索、导入与重建索引。

设计取舍：
1. **读写分离的权限**：查询类接口对所有登录用户开放（个人版也要能查法条），
   导入与重建索引属于运维动作，仅 ADMIN 可用。
2. **以数据库为准**：kb_article 是法条的唯一事实来源，向量库只是它的派生索引。
   因此导入只写库并明确返回 ``need_reindex``，重建索引单独一个接口，
   避免「导入一半失败、向量与库不一致」的脏状态。
3. **检索复用原 RAG**：不在这里另写一套召回逻辑，直接走 legal_rag.LegalRAG，
   保证接口返回的证据与审查报告里引用的法条是同一套排序结果。
"""
from __future__ import annotations

import hashlib
import time
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.deps import PageParams, get_current_user, require_roles
from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError, ParamError
from app.core.logging import get_logger
from app.core.response import ok
from app.core.response import page as page_data
from app.db.session import get_db
from app.models.kb import KbArticle, KbDocument, KbLaw
from app.models.sys import ROLE_ADMIN, SysUser
from app.schemas.knowledge import ReindexIn, LawImportIn

logger = get_logger(__name__)

router = APIRouter(prefix="/kb", tags=["知识库"])


def _law_active():
    """kb_law 未软删。写成函数是为了和项目里其它模块保持同一种表达方式。"""
    return KbLaw.deleted_at.is_(None)


def _iso(value: Optional[date]) -> Optional[str]:
    return value.isoformat() if value else None


def _law_brief(law: KbLaw) -> dict:
    return {
        "id": law.id,
        "law_name": law.law_name,
        "short_name": law.short_name,
        "law_level": law.law_level,
        "domain": law.domain,
        "status": law.status,
        "article_count": law.article_count,
        "effective_date": _iso(law.effective_date),
        "revision_date": _iso(law.revision_date),
    }


def _article_brief(art: KbArticle, law_name: str = "") -> dict:
    return {
        "id": art.id,
        "law_id": art.law_id,
        "law_name": law_name,
        "article_no": art.article_no,
        "article_index": art.article_index,
        "chapter": art.chapter,
        "status": art.status,
        "char_count": art.char_count,
        "content": art.content,
    }


# --------------------------------------------------------------------------- #
# 法律
# --------------------------------------------------------------------------- #
@router.get("/laws", summary="法律列表（分页 + 筛选）", response_model=None)
def list_laws(
    keyword: Optional[str] = Query(None, description="按全称/简称模糊匹配"),
    domain: Optional[str] = Query(None, description="民事/劳动/刑事/行政/金融/知识产权"),
    status: Optional[str] = Query(None, description="现行有效/已修订/已废止"),
    p: PageParams = Depends(),
    _: SysUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    conds = [_law_active()]
    if keyword:
        kw = keyword.strip()
        conds.append(or_(KbLaw.law_name.like(f"%{kw}%"), KbLaw.short_name.like(f"%{kw}%")))
    if domain:
        conds.append(KbLaw.domain == domain)
    if status:
        conds.append(KbLaw.status == status)

    total = db.scalar(select(func.count()).select_from(KbLaw).where(*conds)) or 0
    rows = db.scalars(
        select(KbLaw).where(*conds).order_by(KbLaw.id).offset(p.offset).limit(p.limit)
    ).all()
    return ok(page_data([_law_brief(x) for x in rows], total, p.page, p.page_size))


@router.get("/laws/{law_id}", summary="法律详情（含章节分布）", response_model=None)
def get_law(
    law_id: int,
    _: SysUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    law = db.scalar(select(KbLaw).where(KbLaw.id == law_id, _law_active()))
    if law is None:
        raise NotFoundError("法律不存在")

    # 章节按该章最小条序号排序，避免「第二章」的字符串序问题
    chap_rows = db.execute(
        select(
            KbArticle.chapter,
            func.count(KbArticle.id),
            func.min(KbArticle.article_index),
        )
        .where(KbArticle.law_id == law_id)
        .group_by(KbArticle.chapter)
        .order_by(func.min(KbArticle.article_index))
    ).all()

    edges = db.execute(
        select(
            func.min(KbArticle.article_index),
            func.max(KbArticle.article_index),
            func.count(KbArticle.id),
        ).where(KbArticle.law_id == law_id)
    ).one()

    data = _law_brief(law)
    data.update(
        {
            "promulgate_org": law.promulgate_org,
            "chapters": [
                {"chapter": c or "未分章", "article_count": n} for c, n, _seq in chap_rows
            ],
            "first_article_index": edges[0],
            "last_article_index": edges[1],
            "actual_article_count": edges[2] or 0,
        }
    )
    return ok(data)


# --------------------------------------------------------------------------- #
# 法条
# --------------------------------------------------------------------------- #
@router.get("/articles", summary="法条列表（分页 + 全文关键字）", response_model=None)
def list_articles(
    law_id: Optional[int] = Query(None, description="限定某部法律"),
    keyword: Optional[str] = Query(None, description="法条正文关键字"),
    chapter: Optional[str] = Query(None, description="章标题，前缀匹配"),
    p: PageParams = Depends(),
    _: SysUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    conds = []
    if law_id is not None:
        conds.append(KbArticle.law_id == law_id)
    if keyword:
        conds.append(KbArticle.content.like(f"%{keyword.strip()}%"))
    if chapter:
        conds.append(KbArticle.chapter.like(f"%{chapter.strip()}%"))

    base = select(KbArticle, KbLaw.law_name).join(KbLaw, KbArticle.law_id == KbLaw.id).where(
        _law_active()
    )
    count_stmt = select(func.count()).select_from(KbArticle).join(
        KbLaw, KbArticle.law_id == KbLaw.id
    ).where(_law_active())
    if conds:
        base = base.where(*conds)
        count_stmt = count_stmt.where(*conds)

    total = db.scalar(count_stmt) or 0
    rows = db.execute(
        base.order_by(KbArticle.law_id, KbArticle.article_index, KbArticle.id)
        .offset(p.offset)
        .limit(p.limit)
    ).all()
    items = [_article_brief(art, law_name) for art, law_name in rows]
    return ok(page_data(items, total, p.page, p.page_size))


@router.get("/articles/{article_id}", summary="法条详情（含替代关系）", response_model=None)
def get_article(
    article_id: int,
    _: SysUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    row = db.execute(
        select(KbArticle, KbLaw)
        .join(KbLaw, KbArticle.law_id == KbLaw.id)
        .where(KbArticle.id == article_id, _law_active())
    ).first()
    if row is None:
        raise NotFoundError("法条不存在")
    art, law = row

    data = _article_brief(art, law.law_name)
    data.update(
        {
            "keywords": art.keywords,
            "law_short_name": law.short_name,
            "law_domain": law.domain,
            "law_level": law.law_level,
            "law_status": law.status,
            "superseded_by": None,
        }
    )
    if art.superseded_by:
        new_art = db.get(KbArticle, art.superseded_by)
        if new_art is not None:
            data["superseded_by"] = {
                "id": new_art.id,
                "article_no": new_art.article_no,
                "content": new_art.content,
            }
    return ok(data)


@router.get("/search", summary="混合检索（BM25 + 向量 + 重排）", response_model=None)
def search_articles(
    q: str = Query(..., min_length=1, max_length=200, description="自然语言问题或法条关键词"),
    top_k: int = Query(6, ge=1, le=20, description="返回条数"),
    agent_domain: Optional[str] = Query(
        None, description="按入库主责Agent过滤：civil_agent/labor_agent/criminal_agent/admin_compliance_agent"
    ),
    _: SysUser = Depends(get_current_user),
) -> dict:
    """直接复用审查链路用的检索引擎，返回的证据与报告引用完全一致。"""
    from app.rag import get_rag

    started = time.perf_counter()
    try:
        rag = get_rag()
        result = rag.search(q, top_k=top_k, agent_domain=agent_domain)
    except Exception as e:  # noqa: BLE001
        logger.exception("知识库检索失败：%s", q)
        raise BusinessRuleError(f"检索失败：{e}") from e

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    evidences = [
        {
            "law_name": ev.law_name,
            "article_no": ev.article_no,
            "chapter": ev.chapter,
            "content": ev.text,
            "score": round(float(ev.score or 0), 4),
            "search_type": ev.search_type,
            "status": ev.status,
        }
        for ev in result.evidences
    ]
    return ok(
        {
            "query": q,
            "expanded_query": getattr(result, "expanded_query", None),
            "total": len(evidences),
            "items": evidences,
            "empty_reason": result.empty_reason,
            "elapsed_ms": elapsed_ms,
            "vector_backend": rag.vector_backend(),
        }
    )


# --------------------------------------------------------------------------- #
# 导入 / 重建索引（管理员）
# --------------------------------------------------------------------------- #
@router.post("/laws/import", summary="导入法律（按条切片写库）", response_model=None)
def import_law(
    body: LawImportIn,
    user: SysUser = Depends(require_roles(ROLE_ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    from app.rag import split_law_articles

    law = db.scalar(select(KbLaw).where(KbLaw.law_name == body.law_name))
    if law is not None and law.deleted_at is None and not body.overwrite:
        raise ConflictError(f"《{body.law_name}》已存在（{law.article_count} 条），如需重建请传 overwrite=true")

    chunks = split_law_articles(
        body.content,
        body.law_name,
        category=body.domain,
        effective_date=_iso(body.effective_date) or "",
        status=body.status,
        source="api_import",
    )
    if not chunks:
        raise ParamError("未解析出任何法条：正文需包含「第X条」形式的条号，且每条正文不少于 4 字")

    # 同一部法律里条号重复（修正案、附则重编号）会让唯一约束报错，按条号保留首个
    seen: set[str] = set()
    picked = []
    for c in chunks:
        if c.article_no in seen:
            continue
        seen.add(c.article_no)
        picked.append(c)
    skipped = len(chunks) - len(picked)

    created = law is None
    if created:
        law = KbLaw(
            law_name=body.law_name,
            short_name=body.short_name,
            law_level=body.law_level,
            domain=body.domain,
            promulgate_org=body.promulgate_org,
            effective_date=body.effective_date,
            revision_date=body.revision_date,
            status=body.status,
            article_count=0,
        )
        db.add(law)
        db.flush()
    else:
        # 覆盖导入：先清空旧法条与旧文档记录，避免与唯一约束冲突
        db.query(KbArticle).filter(KbArticle.law_id == law.id).delete(synchronize_session=False)
        db.query(KbDocument).filter(KbDocument.law_id == law.id).delete(synchronize_session=False)
        law.short_name = body.short_name or law.short_name
        law.law_level = body.law_level
        law.domain = body.domain
        law.promulgate_org = body.promulgate_org or law.promulgate_org
        law.effective_date = body.effective_date or law.effective_date
        law.revision_date = body.revision_date or law.revision_date
        law.status = body.status
        law.deleted_at = None

    for c in picked:
        db.add(
            KbArticle(
                law_id=law.id,
                article_no=c.article_no,
                article_index=c.metadata.get("article_int"),
                chapter=c.chapter or None,
                content=c.text,
                char_count=len(c.text),
                status=body.status,
            )
        )

    law.article_count = len(picked)
    db.add(
        KbDocument(
            law_id=law.id,
            file_name=f"{body.law_name}.txt",
            file_path="db://kb_article",
            file_hash=hashlib.sha256(f"{body.law_name}|{body.content}".encode("utf-8")).hexdigest(),
            chunk_count=len(picked),
            ingest_status="SUCCESS",
            uploaded_by=user.id,
        )
    )
    db.commit()
    db.refresh(law)

    logger.info("导入法律《%s》%s 条（跳过重复条号 %s 条）", law.law_name, len(picked), skipped)
    return ok(
        {
            "law_id": law.id,
            "law_name": law.law_name,
            "article_count": len(picked),
            "skipped_duplicated": skipped,
            "created": created,
            "need_reindex": True,
            "hint": "法条已入库，调用 POST /api/v1/kb/reindex 重建向量索引后即可被检索命中",
        }
    )


@router.post("/reindex", summary="从数据库重建向量索引（管理员）", response_model=None)
def reindex(
    body: ReindexIn = ReindexIn(),
    _: SysUser = Depends(require_roles(ROLE_ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    """把 kb_article 全量回灌到向量库。

    以数据库为唯一事实来源，重跑本接口即可让「手工改库」「导入失败重试」
    这类情况恢复到一致状态，不需要去翻 knowledge_base 目录。
    """
    from legal_rag.chunking import CATEGORY_AGENT_MAP
    from legal_rag.schemas import LawChunk
    from app.rag import get_rag

    rows = db.execute(
        select(KbArticle, KbLaw)
        .join(KbLaw, KbArticle.law_id == KbLaw.id)
        .where(_law_active())
        .order_by(KbArticle.law_id, KbArticle.article_index, KbArticle.id)
    ).all()
    if not rows:
        raise BusinessRuleError("知识库为空，请先导入法律")

    chunks = []
    for seq, (art, law) in enumerate(rows):
        mapping = CATEGORY_AGENT_MAP.get(law.domain or "", {})
        chunks.append(
            LawChunk(
                chunk_id=f"{law.law_name}|{art.article_no}",
                law_name=law.law_name,
                article_no=art.article_no,
                chapter=art.chapter or "",
                text=art.content,
                source="kb_article",
                metadata={
                    "category": law.domain or "",
                    "agent": mapping.get("agent", ""),
                    "scenario_tags": list(mapping.get("tags", [])),
                    "revision": _iso(law.revision_date) or "",
                    "effective_date": _iso(law.effective_date) or "",
                    "status": law.status,
                    "doc_id": f"law_{law.id}",
                    "seq": seq,
                    "article_int": art.article_index,
                    "article_id": art.id,
                },
            )
        )

    started = time.perf_counter()
    rag = get_rag()
    rag.build(chunks)
    if body.persist:
        rag.save()
    elapsed_ms = int((time.perf_counter() - started) * 1000)

    logger.info("重建索引完成：%s 条，耗时 %sms", len(chunks), elapsed_ms)
    return ok(
        {
            "chunks": len(chunks),
            "laws": len({c.law_name for c in chunks}),
            "vector_backend": rag.vector_backend(),
            "persisted": body.persist,
            "elapsed_ms": elapsed_ms,
        }
    )
