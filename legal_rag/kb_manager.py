# -*- coding: utf-8 -*-
"""
【新增】法律知识库管理模块（管理员后台专用）
================================================================
⛔ 永久安全禁令（全项目强制生效 · 不可绕过 · 不可忽略）
禁止使用程序自动抓取政府官网法条。本项目法律素材来源仅限本地开源数据集
或人工复制保存的本地文档。
  1. ❌ 永久禁止编写、运行任何爬虫、网页抓取、HTTP批量请求、并发访问、
        爆破、自动翻页、IP轮换、代理抓取代码；
  2. ❌ 永久禁止自动化访问、拉取、采集国家法律法规数据库、各级人民政府、
        法院、司法等一切政府官方网站；任何自动请求政府官网的逻辑一律禁止生成；
  3. ✅ 法律文本仅允许两种来源：① 已下载至本地的法律文本文件；
        ② 从公开GitHub仓库下载的打包好的静态数据集（仅下载仓库内已存在的
        文本文件，不运行仓库内任何爬虫脚本）；
  4. ⛔ 任何时候都不得主动联网抓取政府网站获取法条；本禁令对项目后续迭代、
        功能更新、知识库扩充全程生效；
  5. 📌 【入库来源审计】本模块是本项目唯一的入库实现，其全部入口
        （ingest_file / ingest_bytes / ingest_text）接收的都是**调用方传入的
        本地文件或本地文件字节流**；本模块不 import requests/urllib/httpx，
        不含任何 URL 下载、定时拉取或后台线程采集逻辑 —— 不存在"后台自动
        联网拉取法条"的隐藏路径。
================================================================
职责：
1. 入库：文件/文本 -> 严格单法条切片 -> 元数据绑定 -> 废止过滤 -> 向量化写入ChromaDB/FAISS；
2. 登记：维护 data/kb_registry.json（法律名称/条数/类别标签/主责Agent/入库时间/生效修订时间）；
3. 清单与删除：列出入库文档、按文档删除（同步清理向量库）；
4. 检索测试：直接调用RAG检索接口，返回原始法条片段+元数据+得分，不经过任何Agent，
   用于排查"法条入库了却搜不到"的问题。

硬性约束：本模块只做"入库/检索调试"，不生成、不改写任何法条内容；
          Guard校验逻辑完全不变，业务链路照旧强制走Guard。
================================================================
"""
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config
from legal_rag.chunking import build_chunks_from_document
from legal_rag.quality_check import check_chunks
from legal_rag.retriever import get_rag
from legal_rag.schemas import LawChunk
from legal_rag.source_format import ADMIN_CATEGORIES, CATEGORY_AGENT_MAP, REPEALED_LAWS

# 知识库管理页面「分类标签」下拉框选项（7 类：民商事/劳动/刑事/行政/知识产权/国企合规/其他）
# 供 frontend/kb_admin.py 的 selectbox 与 /api/kb/categories 使用
CATEGORIES = list(ADMIN_CATEGORIES)

# 全量类别键（含原有 9 类），供目录扫描 / 批量脚本等场景兼容使用
ALL_CATEGORIES = list(CATEGORY_AGENT_MAP.keys())


# ---------------------------------------------------------------- 工具
def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def make_doc_id(law_name: str, category: str = "") -> str:
    """文档ID：同一部法律（同类别）重复上传时视为覆盖更新"""
    h = hashlib.sha1(f"{law_name}|{category}".encode("utf-8")).hexdigest()[:12]
    return f"doc-{h}"


def is_repealed(law_name: str) -> Tuple[bool, str]:
    """废止法律黑名单比对（与 quality_check 同一份黑名单）"""
    for rp in REPEALED_LAWS:
        if rp and rp in (law_name or ""):
            return True, f"命中废止/被替代法律黑名单：{rp}"
    return False, ""


# ---------------------------------------------------------------- 管理器
class KBManager:
    """知识库管理器（管理页与后端管理接口共用）"""

    def __init__(self):
        self.registry_path: Path = config.KB_REGISTRY_PATH
        self.chunks_path: Path = config.KB_CHUNKS_PATH
        self.registry: Dict = self._load_registry()
        self.chunks: List[LawChunk] = self._load_chunks()

    # ---------------- 持久化 ----------------
    def _load_registry(self) -> Dict:
        if self.registry_path.exists():
            try:
                return json.loads(self.registry_path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"docs": []}

    def _save_registry(self) -> None:
        self.registry_path.parent.mkdir(parents=True, exist_ok=True)
        self.registry_path.write_text(
            json.dumps(self.registry, ensure_ascii=False, indent=1), encoding="utf-8")

    def _load_chunks(self) -> List[LawChunk]:
        if self.chunks_path.exists():
            try:
                raw = json.loads(self.chunks_path.read_text(encoding="utf-8"))
                return [LawChunk(**r) for r in raw]
            except Exception:
                pass
        return []

    def _save_chunks(self) -> None:
        self.chunks_path.parent.mkdir(parents=True, exist_ok=True)
        self.chunks_path.write_text(
            json.dumps([c.model_dump() for c in self.chunks], ensure_ascii=False), encoding="utf-8")

    # ---------------- 入库 ----------------
    def ingest_text(self, text: str, law_name: str, category: str = "民商事核心",
                    revision: str = "", effective_date: str = "",
                    source_file: str = "manual_input") -> Dict:
        """
        文本 -> 入库。返回入库自检结果（含条数、剔除项、元数据样例）。
        """
        if not (text or "").strip():
            return {"ok": False, "error": "文本为空，未解析到任何内容"}
        if not law_name.strip():
            return {"ok": False, "error": "法律名称为必填项"}

        # 1) 废止过滤（第一道：按法律名称）
        repealed, why = is_repealed(law_name)
        if repealed:
            return {"ok": False, "error": f"拒绝入库：{why}。本系统只入库现行有效法律。"}

        doc_id = make_doc_id(law_name, category)

        # 2) 严格单法条粒度切片 + 元数据绑定
        chunks, stats = build_chunks_from_document(
            text, law_name=law_name, category=category, revision=revision,
            effective_date=effective_date, doc_id=doc_id, source="knowledge_base")
        if not chunks:
            return {"ok": False, "error": "未解析出任何合法条号（需形如『第一条 …』的单法条格式），"
                                          "请检查文件是否为法律条文原文。"}

        # 3) 质量自检（去重/废止/完整性），第二道过滤
        cleaned, rep = check_chunks(chunks)
        if not cleaned:
            return {"ok": False, "error": "全部条文未通过质量自检（重复或条号不完整），未入库。",
                    "self_check": rep}

        # 4) 覆盖式入库：同 doc_id 先移除旧数据
        self._remove_doc_chunks(doc_id)
        self.chunks.extend(cleaned)

        # 5) 重建索引（ChromaDB 向量库 + BM25），并同步全局RAG单例
        # 【P0-续-4】索引重建被并发锁拒绝时：本次入库失败（数据已登记的旧块保持不变），提示稍后重试
        index_info = self.rebuild_index()
        if index_info.get("error"):
            return {"ok": False,
                    "error": f"{index_info['error']}（法条数据已接收，请稍后重试同一文件完成索引更新）"}

        # 6) 写登记表
        entry = {
            "doc_id": doc_id,
            "law_name": law_name,
            "category": category,
            "agent": CATEGORY_AGENT_MAP.get(category, {}).get("agent", ""),
            "scenario_tags": CATEGORY_AGENT_MAP.get(category, {}).get("tags", []),
            "revision": revision,
            "effective_date": effective_date,
            "source_file": source_file,
            "chunk_count": len(cleaned),
            "ingested_at": _now(),
            "status": "现行有效",
        }
        self.registry["docs"] = [d for d in self.registry["docs"] if d.get("doc_id") != doc_id]
        self.registry["docs"].append(entry)
        self._save_registry()
        self._save_chunks()

        return {"ok": True, "document": entry, "self_check": rep,
                "chunk_stats": stats, "index": index_info,
                "removed_invalid": rep.get("invalid_removed", 0),
                "removed_duplicated": rep.get("dedup_removed", 0),
                "removed_repealed": rep.get("repealed_removed", 0)}

    def ingest_file(self, path: str, law_name: str = "", category: str = "民商事核心",
                    revision: str = "", effective_date: str = "") -> Dict:
        """从本地文件入库（txt/docx/pdf），法律名称默认取文件名"""
        from document_parse.parser import parse_document
        p = Path(path)
        if not p.exists():
            return {"ok": False, "error": f"文件不存在：{path}"}
        try:
            text = parse_document(str(p))
        except Exception as e:
            return {"ok": False, "error": f"文档解析失败：{e}"}
        return self.ingest_text(text, law_name=law_name or p.stem, category=category,
                                revision=revision, effective_date=effective_date,
                                source_file=p.name)

    def ingest_bytes(self, data: bytes, filename: str, law_name: str = "",
                     category: str = "民商事核心", revision: str = "",
                     effective_date: str = "") -> Dict:
        """从上传的字节流入库（管理页/管理接口用）"""
        import tempfile
        suffix = Path(filename or "upload.txt").suffix or ".txt"
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tf:
            tf.write(data)
            tmp = tf.name
        try:
            return self.ingest_file(tmp, law_name=law_name or Path(filename).stem,
                                    category=category, revision=revision,
                                    effective_date=effective_date)
        finally:
            Path(tmp).unlink(missing_ok=True)

    # ---------------- 清单 / 删除 ----------------
    def list_documents(self) -> List[Dict]:
        docs = []
        for d in self.registry.get("docs", []):
            dd = dict(d)
            dd["chunk_count_now"] = sum(1 for c in self.chunks
                                        if c.metadata.get("doc_id") == d.get("doc_id"))
            docs.append(dd)
        return sorted(docs, key=lambda x: x.get("ingested_at", ""), reverse=True)

    def delete_document(self, doc_id: str) -> Dict:
        if not doc_id:
            return {"ok": False, "error": "缺少 doc_id"}
        hit = [d for d in self.registry.get("docs", []) if d.get("doc_id") == doc_id]
        if not hit:
            return {"ok": False, "error": f"未找到入库文档：{doc_id}"}
        removed = self._remove_doc_chunks(doc_id)
        self.registry["docs"] = [d for d in self.registry["docs"] if d.get("doc_id") != doc_id]
        self._save_registry()
        self._save_chunks()
        index_info = self.rebuild_index()
        return {"ok": True, "deleted": hit[0].get("law_name"), "doc_id": doc_id,
                "removed_chunks": removed, "index": index_info}

    def delete_documents(self, doc_ids: List[str]) -> Dict:
        """批量删除"""
        results = [self.delete_document(i) for i in (doc_ids or [])]
        return {"ok": all(r.get("ok") for r in results) if results else False,
                "deleted_count": sum(1 for r in results if r.get("ok")), "results": results}

    def _remove_doc_chunks(self, doc_id: str) -> int:
        before = len(self.chunks)
        self.chunks = [c for c in self.chunks if c.metadata.get("doc_id") != doc_id]
        self._save_chunks()
        return before - len(self.chunks)

    def clear_all(self) -> Dict:
        self.chunks, self.registry = [], {"docs": []}
        self._save_chunks()
        self._save_registry()
        rag = get_rag()
        rag.chunks = []
        if getattr(rag, "chroma", None) is not None:
            rag.chroma.reset()
        return {"ok": True, "message": "知识库已清空"}

    # ---------------- 索引重建 ----------------
    def rebuild_index(self) -> Dict:
        """把全部入库chunk重建到统一RAG索引（BM25 + ChromaDB向量库），并刷新全局单例。
        【P0-续-4】索引重建是写操作：并发时会被文件锁拒绝，此处转为业务提示不抛异常。"""
        rag = get_rag()
        try:
            rag.build(self.chunks)
        except Exception as e:
            if "正在执行知识库更新" in str(e):
                return {"error": str(e)}
            raise
        self._save_chunks()
        info = {
            "total_chunks": len(rag.chunks),
            "vector_backend": rag.vector_backend(),
            "chroma": rag.chroma.status() if getattr(rag, "chroma", None) is not None else {"available": False},
        }
        return info

    # ---------------- 检索测试（不经过Agent） ----------------
    def retrieval_test(self, query: str, top_k: int = 8,
                       agent_domain: str = "", category: str = "") -> Dict:
        """
        直接调用RAG检索接口，返回原始结果，用于验证"法条入没入库、搜不搜得到"。
        不经过任何Agent、不经过Guard，纯检索调试。
        """
        rag = get_rag()
        if not query.strip():
            return {"ok": False, "error": "请输入检索关键词"}
        if not rag.chunks:
            return {"ok": False, "query": query, "hit_count": 0, "evidences": [],
                    "message": "知识库为空：请先在【文档上传区】导入法律条文后再检索。"}

        result = rag.search(query, top_k=top_k, agent_domain=agent_domain or None)
        evidences = []
        for e in result.evidences:
            if category and e.scenario_tags and category not in "、".join(e.scenario_tags):
                pass  # 展示用不过滤，保留全部命中，便于排查
            evidences.append({
                "law_name": e.law_name, "article_no": e.article_no, "chapter": e.chapter,
                "text": e.text, "score": round(e.score, 6), "search_type": e.search_type,
                "agent_domain": e.agent_domain, "scenario_tags": e.scenario_tags,
                "revision": e.revision, "effective_date": e.effective_date,
                "doc_id": next((c.metadata.get("doc_id", "") for c in rag.chunks
                                if c.law_name == e.law_name and c.article_no == e.article_no), ""),
            })
        if not evidences:
            return {"ok": True, "query": query, "hit_count": 0, "evidences": [],
                    "message": f"未检索到与「{query}」匹配的法条。请确认：① 该法条已入库；"
                               f"② 关键词含法条正文用词；③ 可换用更具体的关键词重试。"}
        return {"ok": True, "query": query, "hit_count": len(evidences), "evidences": evidences,
                "message": f"命中 {len(evidences)} 条法条"}

    # ---------------- 统计 ----------------
    def summary(self) -> Dict:
        rag = get_rag()
        by_cat: Dict[str, int] = {}
        by_law: Dict[str, int] = {}
        for c in self.chunks:
            cat = c.metadata.get("category", "未分类") or "未分类"
            by_cat[cat] = by_cat.get(cat, 0) + 1
            by_law[c.law_name] = by_law.get(c.law_name, 0) + 1
        return {
            "total_documents": len(self.registry.get("docs", [])),
            "total_chunks": len(self.chunks),
            "total_chunks_in_index": len(rag.chunks),
            "by_category": by_cat,
            "by_law": by_law,
            "vector_backend": rag.vector_backend(),
            "llm_offline": not bool(config.LLM_API_KEY),
        }


_manager: Optional[KBManager] = None


def get_kb_manager() -> KBManager:
    """全局单例：管理页与管理接口复用同一份入库登记与索引"""
    global _manager
    if _manager is None:
        _manager = KBManager()
    return _manager
