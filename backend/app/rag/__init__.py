# -*- coding: utf-8 -*-
"""检索增强（RAG）兼容层。

原实现位于项目根 ``legal_rag/``：三级降级向量后端（Chroma → FAISS → numpy）、
BM25 稀疏检索、bge 重排、单法条粒度切片。本包仅重新导出，不改内部逻辑。
"""
from app.core.paths import ensure_project_root_on_path

ensure_project_root_on_path()

from legal_rag.chunking import cn_to_int, normalize_article_no, split_law_articles  # noqa: E402
from legal_rag.retriever import LegalRAG, get_rag  # noqa: E402
from legal_rag.schemas import LawChunk, RetrievalResult, RetrievedEvidence  # noqa: E402

__all__ = [
    "LegalRAG",
    "get_rag",
    "LawChunk",
    "RetrievalResult",
    "RetrievedEvidence",
    "split_law_articles",
    "normalize_article_no",
    "cn_to_int",
]
