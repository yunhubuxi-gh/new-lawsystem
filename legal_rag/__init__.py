# -*- coding: utf-8 -*-
"""legal_rag 模块：统一法律RAG检索（BM25+FAISS混合检索、证据溯源、导入接口）。"""
from legal_rag.schemas import LawChunk, RetrievedEvidence, RetrievalResult
from legal_rag.retriever import LegalRAG, get_rag

__all__ = ["LawChunk", "RetrievedEvidence", "RetrievalResult", "LegalRAG", "get_rag"]
