# -*- coding: utf-8 -*-
"""
【新增】ChromaDB 持久化向量库封装
================================================================
定位：为统一RAG提供 ChromaDB 向量检索后端（任务要求"写入ChromaDB向量库"）。

设计原则（不破坏原有逻辑）：
- 纯增量：原 legal_rag/retriever.py 的 FAISS/numpy 向量路径完整保留；
- 自动降级：未安装 chromadb 或初始化异常时 available=False，
  retriever 自动回退到原有 FAISS/numpy 路径，5大业务模式不受影响；
- 自算向量：嵌入统一由 legal_rag/embedder.py 产出后传入，
  不启用 Chroma 默认嵌入函数（避免其联网下载 ONNX 模型）。
================================================================
"""
from typing import Dict, List, Optional, Sequence, Tuple

import config


class ChromaStore:
    """ChromaDB 向量库（幂等初始化；异常一律降级，不向外抛错中断业务）"""

    def __init__(self, persist_dir=None, collection_name: Optional[str] = None):
        self.persist_dir = str(persist_dir or config.CHROMA_DIR)
        self.collection_name = collection_name or config.CHROMA_COLLECTION
        self.client = None
        self.collection = None
        self.available = False
        self.error = ""
        if not config.USE_CHROMA:
            self.error = "config.USE_CHROMA=0，已禁用ChromaDB，走原FAISS向量路径"
            return
        self._init()

    def _init(self) -> None:
        try:
            import chromadb
            from pathlib import Path
            Path(self.persist_dir).mkdir(parents=True, exist_ok=True)
            self.client = chromadb.PersistentClient(path=self.persist_dir)
            # cosine 距离空间：distance = 1 - 余弦相似度
            self.collection = self.client.get_or_create_collection(
                name=self.collection_name, metadata={"hnsw:space": "cosine"})
            self.available = True
        except Exception as e:  # 降级：不影响业务
            self.client, self.collection, self.available = None, None, False
            self.error = f"{type(e).__name__}: {e}"

    # ---------- 写入 ----------
    def rebuild(self, ids: Sequence[str], embeddings: Sequence[Sequence[float]],
                documents: Sequence[str], metadatas: Sequence[dict]) -> int:
        """全量重建集合（先删后建），保证与内存chunks严格一致"""
        if not self.available:
            return 0
        try:
            self.client.delete_collection(self.collection_name)
        except Exception:
            pass
        self.collection = self.client.get_or_create_collection(
            name=self.collection_name, metadata={"hnsw:space": "cosine"})
        return self._add(ids, embeddings, documents, metadatas)

    def add(self, ids: Sequence[str], embeddings: Sequence[Sequence[float]],
            documents: Sequence[str], metadatas: Sequence[dict]) -> int:
        """增量写入（同id覆盖）"""
        if not self.available:
            return 0
        return self._add(ids, embeddings, documents, metadatas)

    def _add(self, ids, embeddings, documents, metadatas) -> int:
        if not ids:
            return 0
        try:
            # Chroma metadata 只接受 str/int/float/bool，先做类型净化
            clean = [self._clean_meta(m) for m in metadatas]
            self.collection.upsert(ids=list(ids), embeddings=[list(map(float, e)) for e in embeddings],
                                   documents=[str(d) for d in documents], metadatas=clean)
            return len(ids)
        except Exception as e:
            self.error = f"upsert失败：{type(e).__name__}: {e}"
            return 0

    @staticmethod
    def _clean_meta(m: dict) -> dict:
        out = {}
        for k, v in (m or {}).items():
            if isinstance(v, (str, int, float, bool)):
                out[k] = v
            elif isinstance(v, (list, tuple)):
                out[k] = "、".join(str(x) for x in v)   # 列表转分隔字符串
            elif v is None:
                out[k] = ""
            else:
                out[k] = str(v)
        return out

    # ---------- 检索 ----------
    def query(self, embedding: Sequence[float], top_k: int = 10,
              where: Optional[dict] = None) -> List[Tuple[str, float]]:
        """返回 [(chunk_id, 相似度)]，相似度=1-distance（cosine），降序"""
        if not self.available:
            return []
        try:
            n = max(1, min(top_k, max(self.count(), 1)))
            res = self.collection.query(query_embeddings=[list(map(float, embedding))],
                                        n_results=n, where=where or None,
                                        include=["distances"])
            ids = (res.get("ids") or [[]])[0]
            dists = (res.get("distances") or [[]])[0]
            return [(i, 1.0 - float(d)) for i, d in zip(ids, dists)]
        except Exception as e:
            self.error = f"query失败：{type(e).__name__}: {e}"
            return []

    # ---------- 维护 ----------
    def get_all_embeddings(self) -> Optional[Dict[str, list]]:
        """取回集合内全部向量（P0性能优化：冷启动复用已持久化向量，跳过全量重新嵌入）。
        返回 {chunk_id: 向量list}；不可用/异常返回None（调用方回退原全量重建路径）。"""
        if not self.available:
            return None
        try:
            res = self.collection.get(include=["embeddings"])
            ids = res.get("ids") or []
            embs = res.get("embeddings") or []
            out = {}
            for i, e in zip(ids, embs):
                # chromadb 不同版本可能返回 numpy 数组或 list，统一转 list
                out[str(i)] = e.tolist() if hasattr(e, "tolist") else list(e)
            return out if out else None
        except Exception as e:
            self.error = f"get_all_embeddings失败：{type(e).__name__}: {e}"
            return None

    def delete_by_doc(self, doc_id: str) -> int:
        """按入库文档ID删除该法律的全部法条（知识库管理页删除功能）"""
        if not self.available or not doc_id:
            return 0
        try:
            before = self.count()
            self.collection.delete(where={"doc_id": doc_id})
            return max(before - self.count(), 0)
        except Exception as e:
            self.error = f"delete失败：{type(e).__name__}: {e}"
            return 0

    def count(self) -> int:
        if not self.available:
            return 0
        try:
            return int(self.collection.count())
        except Exception:
            return 0

    def reset(self) -> None:
        if not self.available:
            return
        try:
            self.client.delete_collection(self.collection_name)
        except Exception:
            pass
        self.collection = self.client.get_or_create_collection(
            name=self.collection_name, metadata={"hnsw:space": "cosine"})

    def status(self) -> Dict:
        return {"available": self.available, "backend": "chromadb" if self.available else "fallback(faiss/numpy)",
                "collection": self.collection_name, "persist_dir": self.persist_dir,
                "count": self.count(), "error": self.error}
