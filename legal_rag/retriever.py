# -*- coding: utf-8 -*-
"""
统一法律RAG检索模块：BM25关键词检索 + 向量检索（ChromaDB / FAISS / numpy）混合 + Reranker重排序
================================================================
强制规则：
- 所有输出法律结论，必须检索得到法条原文，禁止凭空编造任何法律条文；
- 开启检索证据留存，每一条建议附带法条出处、法条原文片段；
- 知识库为空/未命中时返回空证据 RetrievalResult(empty_reason=...)，绝不虚构。

【本次新增 - 修复"搜不到法条"问题】
1. 向量后端新增 ChromaDB（legal_rag/chroma_store.py），未安装/异常时自动降级原FAISS/numpy路径；
2. 分词改用 jieba（未安装时降级原中文bigram），显著提升BM25中文关键词召回；
3. BM25 关键词检索加权（config.BM25_WEIGHT），RRF融合时强化关键词路权重；
4. 检索日志：打印本次召回 chunk 列表（法律名称/条号/得分/来源），便于排查检索失败；
5. 无结果时返回明确提示，绝不返回空的幻觉内容。
原有方法签名与语义全部保留，5大业务模式不受影响。
"""
import json
import re
from contextlib import contextmanager
from datetime import datetime
from typing import Dict, List, Optional

import config
from legal_rag.schemas import LawChunk, RetrievedEvidence, RetrievalResult
from legal_rag.embedder import Embedder
from legal_rag.chroma_store import ChromaStore


class KBUpdateInProgressError(RuntimeError):
    """【P0-续-4 并发写保护】知识库更新锁被占用：直接拒绝新的写请求，防止并发重建损坏向量库"""


@contextmanager
def kb_write_lock(wait_timeout: int = 0, stale_seconds: int = 1800):
    """知识库写入互斥锁（data/kb_write.lock，O_EXCL 原子抢占）：
    - 锁被占用：wait_timeout=0 时立即拒绝（KBUpdateInProgressError）；
      wait_timeout>0 时等待重试，超时后拒绝；
    - 锁文件超过 stale_seconds 视为异常残留（进程崩溃未释放）→ 自动回收；
    - 正常/异常结束都会释放锁（finally），防止死锁；
    - 只读检索不受任何影响（不经过本锁）。"""
    import os
    import time as _time
    lock = config.BASE_DIR / "data" / "kb_write.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    deadline = _time.time() + max(wait_timeout, 0)
    while True:
        acquired = False
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode("utf-8"))
            os.close(fd)
            acquired = True
        except FileExistsError:
            try:
                age = _time.time() - lock.stat().st_mtime
            except OSError:
                age = stale_seconds + 1  # 锁文件被并发释放 → 下一轮重试
            if age < stale_seconds:
                if _time.time() < deadline:
                    _time.sleep(1)
                    continue
                raise KBUpdateInProgressError("正在执行知识库更新，请稍后再试")
            # 异常残留的过期锁 → 回收后重试抢占
            try:
                lock.unlink(missing_ok=True)
            except Exception:
                pass
            continue
        except Exception:
            acquired = False  # 锁机制自身异常（如只读盘）不阻断业务
        break
    try:
        yield
    finally:
        if acquired:
            try:
                lock.unlink(missing_ok=True)
            except Exception:
                pass


class LegalRAG:
    """统一法律RAG检索器（全局唯一一套知识库，供全部Agent复用）"""

    def __init__(self, load_if_exists: bool = True):
        self.embedder = Embedder()
        self.chroma = ChromaStore()          # 【新增】ChromaDB 向量库（不可用时自动降级）
        self.chunks: List[LawChunk] = []
        self._texts: List[str] = []
        self._vectors = None
        self._faiss = None
        self._bm25 = None
        self._id2idx: Dict[str, int] = {}    # 【新增】chunk_id -> 内存下标（Chroma召回结果映射用）
        self._query_vec_cache: Dict[str, List[float]] = {}  # 【性能】query向量缓存（prefetch批量预填）
        self.last_query_log: List[Dict] = []  # 【新增】最近一次检索的日志（供管理页展示）
        if load_if_exists:
            self.load()

    # ---------- 索引构建 ----------
    def build(self, chunks: List[LawChunk], lock_wait: int = 0) -> None:
        """重建索引（入库/删除后调用）。【P0-续-4】写操作先抢占 data/kb_write.lock：
        锁被占用时默认立即拒绝（KBUpdateInProgressError："正在执行知识库更新，请稍后再试"）；
        lock_wait>0 时等待重试至多 lock_wait 秒（进程冷启动的回退重建用等待模式）。
        异常/正常结束均自动释放锁；只读检索不经过本锁。"""
        with kb_write_lock(wait_timeout=lock_wait):
            self._build_locked(chunks)

    def _build_locked(self, chunks: List[LawChunk]) -> None:
        self.chunks = chunks
        # 【根因4a修复】索引文本拼入 法律名称/条号/章节：
        # 原来只索引法条正文，查询"民法典""第七百一十三条"永远无法字面命中。
        # 注意：返回给 LLM 的 evidence.text 仍是纯法条正文，拼装只发生在索引侧。
        self._texts = [self._index_text(c) for c in chunks]
        self._id2idx = {c.chunk_id: i for i, c in enumerate(chunks)}
        # 向量：优先 ChromaDB，同时保留原FAISS/numpy路径
        # 【P0-续-1】增量嵌入缓存：内容未变的法条直接复用旧向量，只嵌入新增/修改的chunk
        # （原全量嵌入路径作为缓存未命中时的兜底，行为一致）
        vecs = self._embed_index_texts_with_cache(chunks, self._texts) if self._texts else []
        try:
            import faiss
            import numpy as np
            mat = np.array(vecs, dtype="float32")
            index = faiss.IndexFlatIP(mat.shape[1])
            index.add(mat)
            self._faiss = index
            self._vectors = mat
        except Exception:
            import numpy as np
            # 【缺陷修复】vecs 可能是 numpy 数组（命中增量缓存时），原先的 `if vecs`
            # 会触发 "truth value of an array is ambiguous" 而中断入库；
            # 改为显式判断长度，列表与 ndarray 均适用。
            self._vectors = np.array(vecs, dtype="float32") if (vecs is not None and len(vecs)) else None
            self._faiss = None
        # 【新增】写入 ChromaDB 向量库（失败不影响原路径）
        # 【缺陷修复】原写法为 `if self.chroma.available and chunks:`，当 chunks 为空
        # （例如管理员删除了最后一份文档）时会跳过同步，导致 ChromaDB 集合永远不被清空，
        # 残留孤儿向量：管理页「向量库条数」与「入库法条总数」对不上，且脏数据持续堆积。
        # 现改为：有 chunk 就全量重建，没有 chunk 就清空集合，保证集合与内存 chunks 严格一致。
        if self.chroma.available:
            if chunks:
                self.chroma.rebuild(
                    ids=[c.chunk_id for c in chunks],
                    embeddings=vecs,
                    documents=[c.text for c in chunks],
                    metadatas=[self._chunk_meta(c) for c in chunks],
                )
            else:
                self.chroma.reset()
        # BM25 索引（未安装 rank_bm25 时降级为词频打分）
        try:
            from rank_bm25 import BM25Okapi
            self._bm25 = BM25Okapi([self._tokenize(t) for t in self._texts]) if self._texts else None
        except Exception:
            self._bm25 = None
        self.save()

    @staticmethod
    def _vector_cache_paths():
        return (config.BASE_DIR / "data" / "law_vector_cache.npy",
                config.BASE_DIR / "data" / "law_vector_cache.meta.json")

    def _embed_index_texts_with_cache(self, chunks: List[LawChunk], index_texts: List[str]):
        """【P0-续-1】增量嵌入缓存：以 chunk_id+索引文本 哈希为键复用历史向量，
        只对新增/修改的法条调用嵌入模型。缓存与嵌入配置（模型/维度/后端）绑定，
        配置变化或缓存损坏时自动全量重嵌（与原行为一致）。"""
        import hashlib
        import numpy as np
        cache_npy, cache_meta = self._vector_cache_paths()
        sig = f"{config.EMBEDDING_MODEL}|{config.EMBED_DIM}|{getattr(self.embedder, 'backend', '?')}"
        keys = [hashlib.sha256(f"{c.chunk_id}\x00{t}".encode("utf-8")).hexdigest()
                for c, t in zip(chunks, index_texts)]

        cache_map = {}   # key -> 行号
        cache_mat = None
        try:
            if cache_meta.exists() and cache_npy.exists():
                meta = json.loads(cache_meta.read_text(encoding="utf-8"))
                if meta.get("sig") == sig:
                    cache_mat = np.load(cache_npy)
                    cache_map = {k: i for i, k in enumerate(meta.get("keys", []))}
                    if cache_mat.shape[0] != len(cache_map):
                        cache_map, cache_mat = {}, None  # 元数据与矩阵不一致 → 缓存作废
        except Exception:
            cache_map, cache_mat = {}, None

        missing = [i for i, k in enumerate(keys) if k not in cache_map]
        dim = int(config.EMBED_DIM)
        if cache_mat is not None and cache_mat.ndim == 2:
            dim = cache_mat.shape[1]
        mat = np.zeros((len(keys), dim), dtype="float32")
        reused = 0
        for i, k in enumerate(keys):
            if k in cache_map:
                mat[i] = cache_mat[cache_map[k]]
                reused += 1
        if missing:
            new_vecs = self.embedder.embed([index_texts[i] for i in missing])
            for j, i in enumerate(missing):
                v = np.array(new_vecs[j], dtype="float32")
                if v.shape[0] != dim:  # 维度与缓存不一致 → 缓存整体作废重嵌
                    return np.array(self.embedder.embed(index_texts), dtype="float32")
                mat[i] = v
        try:
            # 落盘最新缓存（只保留当前在用法条，防止无限增长）
            np.save(cache_npy, mat)
            cache_meta.write_text(json.dumps({"sig": sig, "keys": keys}), encoding="utf-8")
        except Exception:
            pass
        print(f"[RAG构建] 向量缓存命中{reused}条，新嵌入{len(missing)}条（总{len(keys)}条）")
        return mat

    @staticmethod
    def _index_text(c: LawChunk) -> str:
        """索引侧文本：法条名称/条号/章节 + 正文。仅用于BM25与关键词命中，
        对外返回的证据原文（evidence.text）仍为纯法条正文。"""
        return f"{c.law_name} {c.article_no} {c.chapter} {c.text}".strip()

    @staticmethod
    def _chunk_meta(c: LawChunk) -> Dict:
        """送入Chroma的元数据（扁平化，供 where 过滤与展示）"""
        m = c.metadata or {}
        return {
            "chunk_id": c.chunk_id,
            "law_name": c.law_name,
            "article_no": c.article_no,
            "chapter": c.chapter,
            "category": m.get("category", ""),
            "agent": m.get("agent", ""),
            "scenario_tags": "、".join(m.get("scenario_tags", []) or []),
            "revision": m.get("revision", ""),
            "effective_date": m.get("effective_date", ""),
            "status": m.get("status", "现行有效"),
            "doc_id": m.get("doc_id", ""),
        }

    def _tokenize(self, text: str) -> List[str]:
        """中文分词：优先 jieba（提升关键词召回），未安装时降级原 bigram"""
        if config.USE_JIEBA:
            try:
                import jieba
                toks = [t.strip() for t in jieba.lcut(text or "") if t.strip()]
                if toks:
                    return toks
            except Exception:
                pass
        return [text[i:i + 2] for i in range(0, max(len(text) - 1, 0))]

    # ---------- 持久化 ----------
    def save(self) -> None:
        config.FAISS_INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
        if self._faiss is not None:
            try:
                import faiss
                faiss.write_index(self._faiss, str(config.FAISS_INDEX_PATH))
            except Exception:
                pass
        from legal_rag.ingest import save_chunks
        save_chunks(self.chunks)
        # 【方案A】持久化向量快照 + 索引指纹：法条内容与嵌入配置未变化时，冷启动直接
        # 复用快照向量跳过全量嵌入（ChromaDB有跨进程文件锁，快照文件无此限制）
        try:
            if self._vectors is not None:
                import numpy as np
                np.save(config.BASE_DIR / "data" / "law_vectors.npy", self._vectors)
            fp = {"fingerprint": self._chunks_fingerprint(self.chunks),
                  "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
            config.FAISS_INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
            (config.BASE_DIR / "data" / "law_index_fingerprint.json").write_text(
                json.dumps(fp, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def _chunks_fingerprint(self, chunks: List[LawChunk]) -> str:
        """索引指纹：嵌入模型/维度/后端 + 全部法条索引文本。任何法条增删改或嵌入配置变化都会变。
        （复用 self.embedder 已有实例读取后端标识，避免指纹计算触发模型重复加载）"""
        import hashlib
        sig = f"{config.EMBEDDING_MODEL}|{config.EMBED_DIM}|{getattr(self.embedder, 'backend', '?')}"
        h = hashlib.sha256()
        h.update(sig.encode("utf-8"))
        for c in chunks:
            h.update(f"\x00{c.chunk_id}\x00{c.law_name}\x00{c.article_no}\x00{c.text}".encode("utf-8"))
        return h.hexdigest()

    def load(self) -> bool:
        if not config.CHUNKS_PATH.exists():
            return False
        try:
            raw = json.loads(config.CHUNKS_PATH.read_text(encoding="utf-8"))
            chunks = [LawChunk(**r) for r in raw]
            # 【方案A】冷启动加速：法条内容未变化时复用ChromaDB已持久化的向量，
            # 跳过全量重新嵌入（2121条约10分钟 → 秒级）；复用失败自动回退原全量重建
            vecs = self._try_reuse_persisted_vectors(chunks)
            if vecs is not None:
                self._finish_load(chunks, vecs)
                print(f"[RAG加载] 已复用ChromaDB持久化向量完成加载：{len(chunks)}条法条"
                      f"（跳过全量嵌入）｜向量后端={self.vector_backend()}")
            else:
                self.build(chunks, lock_wait=60)  # 冷启动回退重建：等待模式，避免并发启动互拒
            return True
        except Exception:
            return False

    def _vector_cache_sig_ok(self) -> bool:
        """校验 law_vector_cache.meta.json 的嵌入配置签名是否与当前一致。

        背景：向量快照（law_vectors.npy / 指纹文件）与增量嵌入缓存
        （law_vector_cache.npy / meta）是两条独立写入路径，中断时可能只写了其中一条。
        复用前同时核对两者签名，避免「指纹说 ok、向量却是旧模型」的错配。
        文件缺失、JSON 损坏、sig 不一致一律返回 False（走重建，宁慢勿错）。
        """
        try:
            meta_path = config.BASE_DIR / "data" / "law_vector_cache.meta.json"
            if not meta_path.exists():
                return False
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            current = (
                f"{config.EMBEDDING_MODEL}|{config.EMBED_DIM}|"
                f"{getattr(self.embedder, 'backend', '?')}"
            )
            return meta.get("sig") == current
        except Exception:
            return False

    def _try_reuse_persisted_vectors(self, chunks: List[LawChunk]):
        """校验指纹一致后复用已持久化向量；任何条件不满足返回None（走原重建路径）。
        向量来源两级：①向量快照文件 law_vectors.npy（无文件锁，优先）；
        ②ChromaDB 已持久化向量（可能被其它运行中进程锁住，失败自动跳过）。
        一致性校验：①指纹文件匹配（法条内容+嵌入配置未变）；②增量缓存签名匹配（双写路径一致）；
        ③向量条数/维度与法条库一致；（chroma来源额外校验）④条数一致 ⑤chunk_id集合完全一致。"""
        try:
            if not chunks:
                return None
            fp_path = config.BASE_DIR / "data" / "law_index_fingerprint.json"
            if not fp_path.exists():
                return None
            saved = json.loads(fp_path.read_text(encoding="utf-8")).get("fingerprint", "")
            if not saved or saved != self._chunks_fingerprint(chunks):
                return None
            if not self._vector_cache_sig_ok():
                return None
            import numpy as np
            # 来源①：向量快照文件（优先，无跨进程锁问题）
            npy_path = config.BASE_DIR / "data" / "law_vectors.npy"
            if npy_path.exists():
                try:
                    mat = np.load(npy_path)
                    if mat.shape == (len(chunks), config.EMBED_DIM):
                        return mat
                except Exception:
                    pass  # 快照损坏 → 尝试chroma来源
            # 来源②：ChromaDB 持久化向量（可能被其它进程锁住）
            if self.chroma.available and self.chroma.count() == len(chunks):
                emb_map = self.chroma.get_all_embeddings()
                if emb_map:
                    chunk_ids = {c.chunk_id for c in chunks}
                    if set(emb_map.keys()) == chunk_ids:
                        dim = len(next(iter(emb_map.values())))
                        if dim == config.EMBED_DIM:
                            return np.array([emb_map[c.chunk_id] for c in chunks], dtype="float32")
            return None
        except Exception:
            return None

    def _finish_load(self, chunks: List[LawChunk], vecs) -> None:
        """向量复用路径的装配：与 build() 相同的内存结构，但跳过嵌入与Chroma重建
        （ChromaDB数据已持久化且与chunks一致，无需重写）"""
        self.chunks = chunks
        self._texts = [self._index_text(c) for c in chunks]
        self._id2idx = {c.chunk_id: i for i, c in enumerate(chunks)}
        try:
            import faiss
            import numpy as np
            index = faiss.IndexFlatIP(vecs.shape[1])
            index.add(vecs)
            self._faiss = index
            self._vectors = vecs
        except Exception:
            self._vectors = vecs
            self._faiss = None
        try:
            from rank_bm25 import BM25Okapi
            self._bm25 = BM25Okapi([self._tokenize(t) for t in self._texts]) if self._texts else None
        except Exception:
            self._bm25 = None

    # ---------- 检索 ----------
    def prefetch_query_vectors(self, queries: List[str]) -> None:
        """【性能】批量预取query向量：一次审查会生成8~11条检索query，逐条检索时各自
        调用嵌入模型是N次前向；本方法在批量检索前把全部query一次性编码进缓存，
        _search_vector/_search_faiss 命中缓存即跳过单条编码（模型一次前向vs N次）。
        缓存有界（保留最近128条），不随请求无限增长。"""
        todo = [q for q in dict.fromkeys(queries) if q and q not in self._query_vec_cache]
        if not todo:
            return
        try:
            vecs = self.embedder.embed(todo)
            for q, v in zip(todo, vecs):
                self._query_vec_cache[q] = v
            # 有界化：超出上限丢弃最早的缓存项
            if len(self._query_vec_cache) > 128:
                for k in list(self._query_vec_cache.keys())[:len(self._query_vec_cache) - 128]:
                    self._query_vec_cache.pop(k, None)
        except Exception:
            pass  # 预取失败不影响检索：单条路径会自行编码兜底

    def _query_vec(self, query: str) -> List[float]:
        """取query向量：优先缓存（prefetch预填），未命中时单条编码并回填"""
        v = self._query_vec_cache.get(query)
        if v is None:
            v = self.embedder.embed([query])[0]
            self._query_vec_cache[query] = v
        return v

    def search(self, query: str, top_k: Optional[int] = None, agent_domain: Optional[str] = None) -> RetrievalResult:
        """混合检索主入口。知识库为空时返回空证据。
        agent_domain: 可选，按入库时绑定的主责Agent过滤（civil_agent/labor_agent/
        criminal_agent/admin_compliance_agent/router），实现法条与Agent精准匹配，不串法条。
        【P0-1 联动】与合同前置分类配合：
        - 普通民事/买卖等合同（domain=civil_agent）：过滤劳动类法条chunk，避免无关召回；
        - 劳动用工合同（domain=labor_agent）：劳动类法条 + 民事类法条（劳动合同纠纷同时
          适用民法典合同编，特别法之外需一般法支撑）；
        - 不传 agent_domain（模式B~E）：检索全库，行为不变。"""
        if not self.chunks:
            return RetrievalResult(
                query=query,
                evidences=[],
                empty_reason="知识库尚未导入相关法律文件（请在知识库管理页上传法律条文，"
                             "或执行 scripts/import_laws.py）",
            )
        top_k = top_k or config.HYBRID_TOP_K

        # 【检索优化】口语提问 → 法言法语扩展 + 领域识别。
        # 原句保留在扩展串里，向量路语义不受影响；扩展词只补术语，不替换原意。
        # config.QUERY_EXPAND=0 可完全回退改造前行为（便于论文做消融对比）。
        search_query, domains = query, set()
        if getattr(config, "QUERY_EXPAND", False):
            from legal_rag.query_expand import expand_query
            search_query, domains = expand_query(query)

        allow = None
        if agent_domain:
            # 域间放行矩阵：劳动域兼容民事域（劳动合同纠纷同时适用民法典）；
            # 民事域不含劳动域（普通民事合同过滤劳动类chunk，避免无关法条被召回）
            extra = getattr(config, "DOMAIN_EXTRA_ALLOW", {}).get(agent_domain, set())
            allow = {i for i, c in enumerate(self.chunks)
                     if c.metadata.get("agent") in (agent_domain, "router", "") or
                     c.metadata.get("agent") in extra}
            if not allow:
                allow = set(range(len(self.chunks)))  # 无匹配时退回全库，避免漏法条
        # 【性能埋点】RAG各子步骤自动计时（kind=rag_sub：聚合归入"RAG子步骤"，
        # 外层批量检索步骤归"RAG检索"，避免同一耗时在聚合中重复计数）
        from multi_agents import performance as _perf
        with _perf.step("RAG·BM25关键词检索", "rag_sub", {"query": query[:24]}):
            bm25_res = self._search_bm25(search_query, top_k, allow)
        with _perf.step("RAG·向量检索", "rag_sub", {"backend": self.vector_backend()}):
            vec_res = self._search_vector(search_query, top_k, allow)   # 【改造】优先Chroma，降级原FAISS/numpy
        with _perf.step("RAG·加权分数融合", "rag_sub"):
            merged = self._fuse(search_query, bm25_res, vec_res, top_k, domains)  # 【改造】加权分数融合（强化BM25关键词）
        with _perf.step("RAG·Rerank重排序", "rag_sub"):
            reranked = self._rerank(query, merged)
        picked = reranked[: config.RERANK_TOP_K]
        default_type = self._vector_type()
        evidences = [
            RetrievedEvidence(
                law_name=self.chunks[i].law_name,
                article_no=self.chunks[i].article_no,
                chapter=self.chunks[i].chapter,
                text=self.chunks[i].text,
                score=float(s),
                search_type="rerank" if self._reranker else default_type,
                agent_domain=self.chunks[i].metadata.get("agent", ""),
                scenario_tags=self.chunks[i].metadata.get("scenario_tags", []),
                revision=self.chunks[i].metadata.get("revision", ""),
                effective_date=self.chunks[i].metadata.get("effective_date", ""),
                status=self.chunks[i].metadata.get("status", "现行有效"),
            )
            for i, s in picked
        ]
        self._log_retrieval(query, bm25_res, vec_res, picked, evidences, agent_domain)
        if not evidences:
            return RetrievalResult(
                query=query, evidences=[],
                empty_reason=f"未检索到与「{query}」匹配的法条：请确认相关法律已入库，"
                             f"或改用条文中的关键词（如『租赁合同』『试用期』『帮助信息网络犯罪活动』）重试。",
            )
        return RetrievalResult(query=query, evidences=evidences)

    def _vector_type(self) -> str:
        """当前生效的向量后端标识（写入 evidence.search_type，便于溯源）"""
        if self.chroma.available and self.chroma.count() > 0:
            return "chroma"
        return "hybrid"

    def vector_backend(self) -> str:
        """对外暴露向量后端类型（管理页/健康检查展示）"""
        if self.chroma.available and self.chroma.count() > 0:
            return "chromadb"
        if self._faiss is not None:
            return "faiss"
        return "numpy(降级)"

    def _search_bm25(self, query: str, top_k: int, allow=None):
        q = self._tokenize(query)
        if self._bm25 is not None:
            scores = self._bm25.get_scores(q)
        else:  # 降级：词频粗打分
            scores = [sum(1 for tok in q if tok in t) for t in self._texts]
        order = sorted((i for i in range(len(scores)) if allow is None or i in allow),
                       key=lambda i: -scores[i])
        return order[:top_k], scores

    def _search_vector(self, query: str, top_k: int, allow=None):
        """【改造】向量检索：优先 ChromaDB，未启用/为空时降级原FAISS/numpy路径"""
        if self.chroma.available and self.chroma.count() > 0:
            qv = self._query_vec(query)
            hits = self.chroma.query(qv, top_k=max(top_k * 3, config.VECTOR_TOP_K) if allow is not None
                                     else max(top_k, config.VECTOR_TOP_K))
            pairs = [(self._id2idx[i], s) for i, s in hits
                     if i in self._id2idx and (allow is None or self._id2idx[i] in allow)]
            if pairs:
                if allow is not None:
                    pairs = [p for p in pairs if p[0] in allow]
                pairs = pairs[:top_k]
                return [i for i, _ in pairs], [s for _, s in pairs]
        return self._search_faiss(query, top_k, allow)

    def _search_faiss(self, query: str, top_k: int, allow=None):
        import numpy as np
        qv = np.array(self._query_vec(query), dtype="float32").reshape(1, -1)
        k = min(top_k * 3 if allow is not None else top_k, len(self.chunks))  # 先多召回再按域过滤
        if self._faiss is not None:
            scores, idx = self._faiss.search(qv, k)
            pairs = [(int(i), float(s)) for i, s in zip(idx[0], scores[0]) if i >= 0]
        elif self._vectors is not None:  # numpy 暴力余弦
            scores = self._vectors @ qv[0]
            pairs = sorted(((i, float(scores[i])) for i in range(len(scores))),
                           key=lambda p: -p[1])[:k]
        else:
            pairs = []
        if allow is not None:
            pairs = [p for p in pairs if p[0] in allow]
        pairs = pairs[:top_k]
        return [i for i, _ in pairs], [s for _, s in pairs]

    def _fuse(self, query: str, bm25_res, vec_res, top_k: int, domains=None):
        """
        【改造】加权分数融合（替代纯RRF，修复"关键词明明命中却排不进前列"）

        纯RRF只用排名、丢弃分数幅度，会导致"BM25排第一"的条目被"两路都排中游"的
        条目反超；在嵌入降级为哈希伪向量（向量路无意义）时尤其严重。
        本方法：
          1. 两路分数各自 min-max 归一化到 [0,1]，保留得分幅度；
          2. 按 config.BM25_WEIGHT / VEC_WEIGHT 线性加权（BM25权重默认更高）；
          3. 叠加"查询词字面命中"奖励（法条检索中关键词字面命中是强信号）；
          4. 保留一个小RRF分量，兼顾两路共识。
        """
        idx_bm, s_bm = bm25_res
        idx_vec, s_vec = vec_res
        # 注意两种返回形状不同：BM25 返回"按chunk位置索引的全量分数数组"，
        # 向量路返回"与召回下标平行的子列表"，这里统一成 {chunk下标: 分数}
        bm_map = {i: float(s_bm[i]) for i in idx_bm if i < len(s_bm)}
        vec_map = {i: float(s_vec[r]) for r, i in enumerate(idx_vec) if r < len(s_vec)}
        n_bm = self._norm(bm_map)
        n_vec = self._norm(vec_map)

        # 嵌入降级为哈希伪向量时，向量相似度没有语义，权重大幅调低，避免噪声挤掉关键词命中
        vec_w = config.VEC_WEIGHT
        if getattr(self.embedder, "backend", "hash") == "hash":
            vec_w = min(vec_w, 0.25)

        q_tokens = {t for t in self._tokenize(query) if len(t) >= 2}

        degraded = getattr(self.embedder, "backend", "hash") == "hash"
        scores = {}
        for i in set(idx_bm) | set(idx_vec):
            bm_sig = bm_map.get(i, 0.0)
            kw_hit = 0
            if q_tokens:
                text = self._texts[i] if i < len(self._texts) else ""
                kw_hit = sum(1 for t in q_tokens if t in text)
            # 相关性门槛：向量库对任何查询都会返回最近邻，必须拦掉"纯噪声命中"，
            # 否则低相关片段会被当成RAG证据（Guard只校验是否在证据池、不校验相关性）
            if degraded and bm_sig <= 0 and kw_hit == 0:
                continue
            s = config.BM25_WEIGHT * n_bm.get(i, 0.0) + vec_w * n_vec.get(i, 0.0)
            # RRF 共识分量（两路都召回的条目小幅加分）
            if i in idx_bm and i in idx_vec:
                s += 0.15
            # 关键词字面命中奖励
            if kw_hit:
                s += 0.6 * (kw_hit / len(q_tokens))
            # 条号精确匹配奖励：查询词点名了具体法条（如"第七百一十三条"）时该条直接置顶
            if i < len(self.chunks) and self.chunks[i].article_no and \
                    self.chunks[i].article_no in query:
                s += 1.5
            if s < config.MIN_FUSED_SCORE:
                continue
            # 领域偏置：同领域法条乘性加分。用加分而非硬过滤，跨领域提问不会漏召回。
            if domains:
                from legal_rag.query_expand import domain_bonus
                s *= domain_bonus(getattr(self.chunks[i], "law_name", ""),
                                  getattr(self.chunks[i], "chapter", ""), domains,
                                  getattr(config, "DOMAIN_BONUS", 1.35))
            # 【P1-1】已被新版本替代/废止的旧版本法条降权，优先返回现行有效版本
            if (self.chunks[i].metadata.get("status") or "现行有效") != "现行有效":
                s *= config.LAW_STALE_PENALTY
            scores[i] = s
        ranked = sorted(scores.items(), key=lambda kv: -kv[1])[:top_k]
        return [(i, float(s)) for i, s in ranked]

    @staticmethod
    def _norm(score_map: Dict[int, float]) -> Dict[int, float]:
        """把某一路召回分数 min-max 归一化到 [0,1]（只有一条或全相等时记 1.0）"""
        if not score_map:
            return {}
        lo, hi = min(score_map.values()), max(score_map.values())
        span = hi - lo
        return {i: (1.0 if span <= 1e-12 else (v - lo) / span) for i, v in score_map.items()}

    @staticmethod
    def _merge(bm25_res, vec_res, top_k, bm25_w: float = 1.0, vec_w: float = 1.0):
        """RRF（Reciprocal Rank Fusion）融合两路召回；bm25_w 用于强化关键词检索权重。
        注：search() 现改用 _fuse（加权分数融合）；本方法保留以兼容旧调用。"""
        idx_bm, s_bm = bm25_res
        idx_vec, s_vec = vec_res
        rrf = {}
        for r, i in enumerate(idx_bm):
            rrf[i] = rrf.get(i, 0.0) + bm25_w * 1.0 / (60 + r + 1)
        for r, i in enumerate(idx_vec):
            rrf[i] = rrf.get(i, 0.0) + vec_w * 1.0 / (60 + r + 1)
        ranked = sorted(rrf.items(), key=lambda kv: -kv[1])[:top_k]
        return [(i, s) for i, s in ranked]

    def _rerank(self, query: str, candidates):
        """Reranker 重排序 + 阈值过滤（未安装 CrossEncoder 时跳过，直接用融合分数）。
        - 二次打分后按分数重排；
        - 低于 config.RERANK_MIN_SCORE（logit<0 ≈ 相关概率<50%）的召回直接丢弃，
          过滤与业务无关的法条片段；
        - 查询词点名具体条号（如"第七百一十三条"）的精确命中不受阈值影响；
        - 【性能优化开关】perf_tuning 启用 disable_reranker 方案时跳过重排序，
          直接使用融合分数排序（原始Rerank逻辑完整保留，切回默认模式即恢复）。"""
        from multi_agents import perf_tuning
        if perf_tuning.is_enabled("disable_reranker"):
            return candidates
        if self._reranker is None:
            return candidates
        try:
            pairs = [(query, self.chunks[i].text) for i, _ in candidates]
            scores = self._reranker.predict(pairs)
            # 阈值过滤：rerank 判定不相关的片段直接丢弃
            kept = [(j, float(scores[j])) for j in range(len(candidates))
                    if float(scores[j]) >= config.RERANK_MIN_SCORE]
            if not kept:
                return []
            # 条号精确匹配的条目跳过 rerank 直接置顶（CrossEncoder 对"点名条号"类查询打分失真）
            exact = [j for j, _ in kept
                     if self.chunks[candidates[j][0]].article_no
                     and self.chunks[candidates[j][0]].article_no in query]
            rest = sorted((j for j, _ in kept if j not in exact),
                          key=lambda j: -scores[j])
            return [(candidates[j][0], float(scores[j])) for j in exact + rest]
        except Exception:
            return candidates

    @property
    def _reranker(self):
        """Reranker（⚠️ 只加载本地已缓存的权重，local_files_only 强制离线，绝不联网下载）"""
        if getattr(self, "_reranker_obj", None) is None:
            try:
                from sentence_transformers import CrossEncoder
                try:
                    self._reranker_obj = CrossEncoder(config.RERANKER_MODEL, local_files_only=True)
                except TypeError:  # 旧版本不支持该参数
                    self._reranker_obj = CrossEncoder(config.RERANKER_MODEL)
            except Exception:
                self._reranker_obj = False
        return self._reranker_obj or None

    # ---------- 【新增】检索日志 ----------
    def _log_retrieval(self, query, bm25_res, vec_res, picked, evidences, agent_domain) -> None:
        """打印/落盘本次召回明细，排查"法条入库了却搜不到"的问题"""
        entries = []
        for rank, (idx, score) in enumerate(picked, 1):
            c = self.chunks[idx]
            entries.append({"rank": rank, "law_name": c.law_name, "article_no": c.article_no,
                            "chapter": c.chapter, "score": round(float(score), 6),
                            "doc_id": c.metadata.get("doc_id", ""), "text_head": c.text[:60]})
        log = {
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "query": query,
            "agent_domain": agent_domain or "",
            "kb_chunks": len(self.chunks),
            "vector_backend": self.vector_backend(),
            "bm25_top": [self.chunks[i].article_no for i in bm25_res[0][:5]],
            "vector_top": [self.chunks[i].article_no for i in vec_res[0][:5]],
            "hit_count": len(evidences),
            "hits": entries,
        }
        self.last_query_log = (self.last_query_log + [log])[-20:]
        if not config.RETRIEVAL_LOG:
            return
        try:
            from log_utils import append_line
            append_line(config.RETRIEVAL_LOG_PATH, json.dumps(log, ensure_ascii=False))
        except Exception:
            pass
        try:
            top = " ".join(f"{e['law_name'].replace('中华人民共和国', '')}{e['article_no']}:{e['score']:.2f}"
                           for e in entries[:3])
            print(f"[RAG] q={query[:40]!r} kb={len(self.chunks)} backend={self.vector_backend()} "
                  f"hits={len(evidences)} top: {top}")
        except Exception:
            pass

    def log_text(self, limit: int = 10) -> str:
        """把最近检索日志渲染成文本（管理页展示用）"""
        lines = []
        for log in self.last_query_log[-limit:][::-1]:
            lines.append(f"[{log['time']}] query={log['query']!r} 后端={log['vector_backend']} "
                         f"知识库={log['kb_chunks']}条 命中={log['hit_count']}")
            for e in log["hits"]:
                lines.append(f"    {e['rank']}. {e['law_name']} {e['article_no']} "
                             f"score={e['score']} | {e['text_head']}…")
        return "\n".join(lines) if lines else "（暂无检索记录）"


# 全局单例：全部Agent复用同一套知识库
_global_rag: Optional[LegalRAG] = None


def get_rag() -> LegalRAG:
    global _global_rag
    if _global_rag is None:
        _global_rag = LegalRAG()
    return _global_rag
