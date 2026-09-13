# -*- coding: utf-8 -*-
"""
【新增】知识库管理接口（管理员后台专用，与普通业务接口隔离）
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
  5. 📌 本组接口只接受调用方上传的本地文件内容，自身不发起任何外部请求，
        不存在后台自动联网拉取法条的隐藏逻辑。
================================================================
接口清单：
- POST   /api/kb/upload              上传法律文档（文件+元数据）→ 切片/向量化入库
- GET    /api/kb/documents           获取全部入库文档清单
- DELETE /api/kb/documents/{doc_id}  删除指定入库文档
- POST   /api/kb/documents/delete    批量删除入库文档
- POST   /api/kb/search-test         知识库检索测试（原始检索结果，不经过Agent/Guard）
- GET    /api/kb/summary             入库统计
- GET    /api/kb/status              向量库与索引状态
- POST   /api/kb/reindex             重建索引
- GET    /api/kb/categories          可选类别标签
- POST   /api/kb/clear               清空知识库（谨慎）

说明：本组接口只做知识库维护，不参与业务问答；原有 /api/review、/api/consult、
/api/draft、/api/compliance、/api/qa 五大业务接口与 Guard 校验逻辑完全不变。
================================================================
"""
from typing import List, Optional

import hmac

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel, Field

import config
from legal_rag.kb_manager import CATEGORIES, get_kb_manager

router = APIRouter(prefix="/api/kb", tags=["知识库管理（管理员）"])


def require_admin_token(x_admin_token: str = Header(default="", alias="X-Admin-Token")):
    """【P0安全加固】知识库写操作统一鉴权依赖：
    - .env 已配置 KB_ADMIN_PASSWORD → 所有写接口必须携带请求头 X-Admin-Token=<口令>；
      （此前口令只在前端页面校验，知道端口就能直接调 API 清空/篡改知识库）
    - 未配置口令 → 放行（保持单机演示开箱可用；前端管理页此时仍整体锁定，启动日志有告警）。
    比对用 hmac.compare_digest 防时序侧信道。"""
    expected = (config.KB_ADMIN_PASSWORD or "").strip()
    if not expected:
        return
    if not x_admin_token or not hmac.compare_digest(x_admin_token.strip(), expected):
        raise HTTPException(401, "管理员鉴权失败：请在请求头 X-Admin-Token 携带 KB_ADMIN_PASSWORD 配置的口令")


class DeleteRequest(BaseModel):
    doc_ids: List[str] = Field(default_factory=list, description="要删除的入库文档ID列表")


class SearchTestRequest(BaseModel):
    query: str = Field(..., description="检索关键词，如：民法典 租赁合同")
    top_k: int = Field(8, description="召回条数")
    agent_domain: str = Field("", description="可选：按主责Agent过滤，如 labor_agent")


class TextIngestRequest(BaseModel):
    text: str = Field(..., description="法律条文原文文本")
    law_name: str = Field(..., description="法律名称，如 中华人民共和国劳动合同法")
    category: str = Field("民商事核心", description="类别标签")
    revision: str = Field("", description="修订版本，如 2012修正")
    effective_date: str = Field("", description="生效日期，如 2013-07-01")


@router.get("/categories", summary="可选的法律类别标签")
async def kb_categories():
    return {"categories": CATEGORIES}


@router.get("/status", summary="向量库与索引状态")
async def kb_status():
    from legal_rag.retriever import get_rag
    kb, rag = get_kb_manager(), get_rag()
    return {
        "chroma": rag.chroma.status(),
        "vector_backend": rag.vector_backend(),
        "reranker": bool(rag._reranker),
        "bm25_weight": __import__("config").BM25_WEIGHT,
        "tokenizer": "jieba" if __import__("config").USE_JIEBA else "bigram",
        "kb_chunks": len(kb.chunks),
        "index_chunks": len(rag.chunks),
    }


@router.get("/summary", summary="入库统计")
async def kb_summary():
    return get_kb_manager().summary()


@router.post("/upload", summary="上传法律文档并入库（文件+元数据）")
async def kb_upload(_admin: None = Depends(require_admin_token),
    file: UploadFile = File(..., description="法律条文文件：txt / docx / pdf"),
    law_name: str = Form("", description="法律名称；留空则取文件名"),
    category: str = Form("民商事核心", description="类别标签：民商事/劳动/刑事/行政/知识产权/国企合规等"),
    revision: str = Form("", description="生效修订时间，如 2012修正"),
    effective_date: str = Form("", description="生效日期，如 2013-07-01"),
):
    data = await file.read()
    if not data:
        raise HTTPException(400, "上传文件为空")
    res = get_kb_manager().ingest_bytes(
        data, filename=file.filename or "upload.txt", law_name=law_name,
        category=category, revision=revision, effective_date=effective_date)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "入库失败"))
    return res


@router.post("/ingest-text", summary="直接以文本入库（批量导入脚本用）")
async def kb_ingest_text(req: TextIngestRequest, _admin: None = Depends(require_admin_token)):
    res = get_kb_manager().ingest_text(
        req.text, law_name=req.law_name, category=req.category,
        revision=req.revision, effective_date=req.effective_date, source_file="api_text")
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "入库失败"))
    return res


@router.get("/documents", summary="获取全部入库文档清单")
async def kb_documents():
    return {"documents": get_kb_manager().list_documents()}


@router.delete("/documents/{doc_id}", summary="删除指定入库文档")
async def kb_delete_one(doc_id: str, _admin: None = Depends(require_admin_token)):
    res = get_kb_manager().delete_document(doc_id)
    if not res.get("ok"):
        raise HTTPException(404, res.get("error", "删除失败"))
    return res


@router.post("/documents/delete", summary="批量删除入库文档")
async def kb_delete_batch(req: DeleteRequest, _admin: None = Depends(require_admin_token)):
    if not req.doc_ids:
        raise HTTPException(400, "doc_ids 不能为空")
    return get_kb_manager().delete_documents(req.doc_ids)


@router.post("/search-test", summary="知识库检索测试（原始检索结果，不经过Agent）")
async def kb_search_test(req: SearchTestRequest):
    return get_kb_manager().retrieval_test(req.query, top_k=req.top_k,
                                           agent_domain=req.agent_domain)


@router.post("/reindex", summary="重建检索索引（BM25 + 向量库）")
async def kb_reindex(_admin: None = Depends(require_admin_token)):
    return get_kb_manager().rebuild_index()


@router.post("/clear", summary="清空知识库（谨慎操作）")
async def kb_clear(confirm: str = Form("", description="需传 yes 才执行"),
                    _admin: None = Depends(require_admin_token)):
    if confirm != "yes":
        raise HTTPException(400, "危险操作：需传 confirm=yes 确认清空知识库")
    return get_kb_manager().clear_all()
