# -*- coding: utf-8 -*-
"""存量 JSON 数据迁移：knowledge_base 注册表 + 法条切片  →  MySQL。

对应《改造实施方案》3.4 节。三条硬要求：

1. **幂等**——可重复执行，不会产生重复法条（靠 (law_id, article_no) 唯一键 + 查存量跳过）；
2. **不改原文**——法条正文原样写入，绝不重新切分（单法条粒度是防幻觉校验的前提）；
3. **可校验**——`--verify` 会随机抽 20 条比对迁移前后的条号与正文是否完全一致。

用法：
    cd backend
    .venv/Scripts/python -m scripts.migrate_json_to_mysql            # 迁移
    .venv/Scripts/python -m scripts.migrate_json_to_mysql --verify   # 迁移后校验
    .venv/Scripts/python -m scripts.migrate_json_to_mysql --dry-run  # 只看统计不写库
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Optional

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent
for p in (str(BACKEND_ROOT), str(PROJECT_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from sqlalchemy import func, select  # noqa: E402

from app.core.logging import get_logger, setup_logging  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.kb import KbArticle, KbDocument, KbLaw  # noqa: E402

logger = get_logger(__name__)

DATA_DIR = PROJECT_ROOT / "data"
REGISTRY_PATH = DATA_DIR / "kb_registry.json"
CHUNKS_PATH = DATA_DIR / "law_chunks.json"

# 知识库的分类标签 → kb_law.domain（检索时按域加权要用）
CATEGORY_TO_DOMAIN = {
    "民商事": "民事",
    "民商事核心": "民事",
    "民事": "民事",
    "劳动": "劳动",
    "劳动用工": "劳动",
    "刑事": "刑事",
    "刑事风险": "刑事",
    "行政": "行政",
    "行政合规": "行政",
    "金融借贷": "金融",
    "金融": "金融",
    "知识产权": "知识产权",
    "民生维权": "民事",
    "宪法基础": "宪法",
    "国企专项合规": "合规",
}

LAW_LEVEL_KEYWORDS = [
    ("司法解释", "司法解释"),
    ("条例", "行政法规"),
    ("办法", "部门规章"),
    ("规定", "司法解释"),
    ("法", "法律"),
]


def _infer_law_level(law_name: str) -> str:
    for keyword, level in LAW_LEVEL_KEYWORDS:
        if keyword in law_name:
            return level
    return "法律"


def _parse_date(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y年%m月%d日"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    # 形如「2020通过」「2012-12-28修订」的脏数据：抽取 4 位年份兜底
    digits = "".join(ch for ch in text[:8] if ch.isdigit())
    if len(digits) >= 4:
        try:
            return date(int(digits[:4]), 1, 1)
        except ValueError:
            return None
    return None


def _load_json(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"缺少数据文件：{path}")
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def migrate(dry_run: bool = False) -> dict:
    registry = _load_json(REGISTRY_PATH).get("docs", [])
    chunks = _load_json(CHUNKS_PATH)
    logger.info("源数据：注册法律 %s 部，法条切片 %s 条", len(registry), len(chunks))

    # 按法律聚合切片，便于回填 article_count 与定位顺序
    by_law: dict[str, list[dict]] = defaultdict(list)
    for chunk in chunks:
        by_law[chunk.get("law_name", "")].append(chunk)

    stats = {"laws": 0, "articles": 0, "documents": 0, "skipped_articles": 0, "skipped_laws": 0}
    if dry_run:
        stats["laws"] = len({r.get("law_name") for r in registry} | set(by_law))
        stats["articles"] = len(chunks)
        logger.info("[dry-run] 预计写入：法律 %s 部，法条 %s 条", stats["laws"], stats["articles"])
        return stats

    db = SessionLocal()
    try:
        law_id_by_name: dict[str, int] = {}

        # ---------- kb_law ----------
        for doc in registry:
            law_name = (doc.get("law_name") or "").strip()
            if not law_name:
                continue
            existing = db.execute(select(KbLaw).where(KbLaw.law_name == law_name)).scalars().first()
            chunk_count = len(by_law.get(law_name, [])) or int(doc.get("chunk_count") or 0)
            category = doc.get("category") or ""

            if existing is None:
                law = KbLaw(
                    law_name=law_name,
                    short_name=_short_name(law_name),
                    law_level=_infer_law_level(law_name),
                    domain=CATEGORY_TO_DOMAIN.get(category, "民事"),
                    effective_date=_parse_date(doc.get("effective_date")),
                    revision_date=_parse_date(doc.get("revision")),
                    status=doc.get("status") or "现行有效",
                    article_count=chunk_count,
                )
                db.add(law)
                db.flush()
                stats["laws"] += 1
            else:
                law = existing
                law.article_count = max(law.article_count, chunk_count)
                stats["skipped_laws"] += 1
            law_id_by_name[law_name] = law.id

        # 注册表里没有、但切片里有的法律（防止漏库）
        for law_name, items in by_law.items():
            if law_name in law_id_by_name:
                continue
            law = KbLaw(
                law_name=law_name,
                short_name=_short_name(law_name),
                law_level=_infer_law_level(law_name),
                domain=CATEGORY_TO_DOMAIN.get(items[0].get("metadata", {}).get("category", ""), "民事"),
                status=items[0].get("metadata", {}).get("status") or "现行有效",
                article_count=len(items),
            )
            db.add(law)
            db.flush()
            law_id_by_name[law_name] = law.id
            stats["laws"] += 1
        db.commit()

        # ---------- kb_article ----------
        existing_keys = {
            (law_id, article_no)
            for law_id, article_no in db.execute(select(KbArticle.law_id, KbArticle.article_no)).all()
        }
        pending: list[KbArticle] = []
        for law_name, items in by_law.items():
            law_id = law_id_by_name.get(law_name)
            if law_id is None:
                continue
            for chunk in items:
                article_no = (chunk.get("article_no") or "").strip()
                if not article_no:
                    stats["skipped_articles"] += 1
                    continue
                if (law_id, article_no) in existing_keys:
                    stats["skipped_articles"] += 1
                    continue
                meta = chunk.get("metadata") or {}
                content = chunk.get("text") or ""
                pending.append(
                    KbArticle(
                        law_id=law_id,
                        article_no=article_no,
                        article_index=meta.get("article_int"),
                        chapter=(chunk.get("chapter") or "")[:100] or None,
                        content=content,
                        char_count=len(content),
                        status=meta.get("status") or "现行有效",
                    )
                )
                existing_keys.add((law_id, article_no))

        if pending:
            db.add_all(pending)
            db.commit()
            stats["articles"] = len(pending)

        # ---------- kb_document ----------
        for doc in registry:
            law_name = (doc.get("law_name") or "").strip()
            law_id = law_id_by_name.get(law_name)
            if law_id is None:
                continue
            source_file = doc.get("source_file") or f"{law_name}.docx"
            file_hash = hashlib.sha256(f"{law_name}|{source_file}".encode("utf-8")).hexdigest()
            exists = db.execute(select(KbDocument).where(KbDocument.file_hash == file_hash)).scalars().first()
            if exists is not None:
                continue
            db.add(
                KbDocument(
                    law_id=law_id,
                    file_name=source_file[:255],
                    file_path=str(PROJECT_ROOT / "knowledge_base" / (doc.get("category") or "未分类")),
                    file_hash=file_hash,
                    chunk_count=int(doc.get("chunk_count") or 0),
                    ingest_status="SUCCESS",
                )
            )
            stats["documents"] += 1
        db.commit()

        total_articles = db.execute(select(func.count()).select_from(KbArticle)).scalar_one()
        total_laws = db.execute(select(func.count()).select_from(KbLaw)).scalar_one()
        logger.info(
            "迁移完成：新增法律 %s 部 / 法条 %s 条 / 文档 %s 条；库内合计 法律 %s 部、法条 %s 条",
            stats["laws"], stats["articles"], stats["documents"], total_laws, total_articles,
        )
        return stats
    finally:
        db.close()


def _short_name(law_name: str) -> str:
    """从全称抽简称：《中华人民共和国民法典》→ 民法典。"""
    name = law_name.replace("《", "").replace("》", "")
    for prefix in ("中华人民共和国", "最高人民法院关于", "最高人民检察院关于"):
        if name.startswith(prefix):
            name = name[len(prefix):]
    return name[:50]


def verify(sample: int = 20) -> bool:
    """随机抽样比对：迁移前后条号与正文必须完全一致。"""
    chunks = _load_json(CHUNKS_PATH)
    db = SessionLocal()
    try:
        random.seed(42)
        samples = random.sample(chunks, min(sample, len(chunks)))
        mismatches = 0
        for chunk in samples:
            law_name = chunk.get("law_name")
            article_no = chunk.get("article_no")
            law = db.execute(select(KbLaw).where(KbLaw.law_name == law_name)).scalars().first()
            if law is None:
                logger.error("校验失败：法律不存在 %s", law_name)
                mismatches += 1
                continue
            article = db.execute(
                select(KbArticle).where(KbArticle.law_id == law.id, KbArticle.article_no == article_no)
            ).scalars().first()
            if article is None:
                logger.error("校验失败：法条不存在 %s %s", law_name, article_no)
                mismatches += 1
                continue
            if article.content != (chunk.get("text") or ""):
                logger.error("校验失败：正文不一致 %s %s", law_name, article_no)
                mismatches += 1

        total = db.execute(select(func.count()).select_from(KbArticle)).scalar_one()
        logger.info("抽样 %s 条，不一致 %s 条；kb_article 总行数 %s", len(samples), mismatches, total)
        return mismatches == 0
    finally:
        db.close()


def main() -> int:
    setup_logging()
    parser = argparse.ArgumentParser(description="JSON → MySQL 存量数据迁移")
    parser.add_argument("--dry-run", action="store_true", help="只统计不写库")
    parser.add_argument("--verify", action="store_true", help="迁移后抽样校验")
    args = parser.parse_args()

    if args.verify:
        return 0 if verify() else 1

    migrate(dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
