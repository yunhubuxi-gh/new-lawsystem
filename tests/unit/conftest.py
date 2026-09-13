# -*- coding: utf-8 -*-
"""
单元测试公共夹具（tests/unit/）
================================================================
只做测试支撑，不改任何业务代码：
- 把项目根目录加入 sys.path（与 tests/test_core_regression.py 同一套路）；
- 提供构造"空载"对象的工具：不加载真实知识库/嵌入模型/Reranker，
  单元测试全程离线、零网络、零LLM调用，不触碰 data/ 下真实知识库文件。
================================================================
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def make_bare_rag(chunks=None, texts=None, backend: str = "hash"):
    """构造一个绕过 __init__ 的 LegalRAG 空载实例：
    不加载 ChromaDB/FAISS/嵌入模型，仅注入纯函数测试所需的最小属性。"""
    from types import SimpleNamespace
    from legal_rag.retriever import LegalRAG

    rag = object.__new__(LegalRAG)
    rag.chunks = chunks or []
    rag._texts = texts if texts is not None else [
        f"{c.law_name} {c.article_no} {c.chapter} {c.text}".strip() for c in rag.chunks
    ]
    rag.embedder = SimpleNamespace(backend=backend)
    rag.chroma = SimpleNamespace(available=False, count=lambda: 0)
    rag._faiss = None
    rag._vectors = None
    rag._bm25 = None
    rag._id2idx = {c.chunk_id: i for i, c in enumerate(rag.chunks)}
    rag._query_vec_cache = {}
    rag.last_query_log = []
    rag._reranker_obj = False  # 强制无 Reranker（不加载 CrossEncoder）
    return rag


def make_chunk(law_name: str, article_no: str, text: str, agent: str = "civil_agent",
               status: str = "现行有效", category: str = "民商事"):
    """构造一个带元数据的 LawChunk（不落盘、不进任何索引）"""
    from legal_rag.schemas import LawChunk
    return LawChunk(
        chunk_id=f"{law_name}|{article_no}",
        law_name=law_name,
        article_no=article_no,
        chapter="",
        text=text,
        source="unit_test",
        metadata={"category": category, "agent": agent, "scenario_tags": [],
                  "revision": "", "effective_date": "", "status": status,
                  "doc_id": "unit", "seq": 0},
    )
