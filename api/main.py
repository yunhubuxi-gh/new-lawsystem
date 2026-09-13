# -*- coding: utf-8 -*-
"""
FastAPI 后端接口层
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
  5. 📌 入库方式唯二，均只读本地文件：管理员在知识库管理页面手动上传本地文件，
        或导入 knowledge_base/<类别>/ 下由人工放入的本地文件。
================================================================
接口1：业务模式选择，支持5种业务模式：
- 模式A /api/review：上传法律文档（multipart）或粘贴文本，选择我方角色，返回结构化审查报告；
- 模式B /api/consult：输入案情描述，返回案情定性、证据清单、维权行动路线；
- 模式C /api/draft：输入文书要素，返回文书初稿（可导出docx /api/draft/export）；
- 模式D /api/compliance：输入业务场景，返回合规体检风险报告；
- 模式E /api/qa：输入问题，返回通俗法条科普解答。
辅助：/api/ingest 导入法律文件到知识库；/api/health 健康检查。
所有接口返回 Pydantic 结构化JSON。
================================================================
硬性强制规则：所有业务接口内部统一走 RouterAgent.dispatch，
Guard校验Agent是必经环节，任何输出不允许绕过该校验。
启动：uvicorn api.main:app --reload --port 8000
"""
import io
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, UploadFile, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

import config
from document_parse.parser import parse_document
from multi_agents.router_agent import RouterAgent
from multi_agents.schemas import FinalOutput
from multi_agents.contract_review import ReviewBlockedError


@asynccontextmanager
async def _lifespan(app: FastAPI):
    """【性能】启动预热：进程拉起时预加载RAG知识库（索引/嵌入模型/BM25），
    避免首个用户请求独自承担全部冷启动耗时；预热失败不阻断启动（首个请求会重试）。"""
    if not (config.KB_ADMIN_PASSWORD or "").strip():
        print("[安全告警] 未配置 KB_ADMIN_PASSWORD：知识库写接口与优化开关接口处于单机演示模式（无鉴权）。"
              "对外部署前请在 .env 中设置 KB_ADMIN_PASSWORD。")
    try:
        from legal_rag.retriever import get_rag
        rag = get_rag()
        print(f"[启动预热] RAG知识库加载完成：{len(rag.chunks)}条法条｜后端={rag.vector_backend()}")
    except Exception as e:
        print(f"[启动预热] RAG预加载失败（将延迟到首个请求重试）：{e}")
    yield


app = FastAPI(title="多Agent法律辅助系统（面向非专业人士）", version="0.1.0",
              lifespan=_lifespan)
# CORS 收敛：本系统前端为 Streamlit（直接进程内调用，不走HTTP），浏览器侧仅本地开发调试需要跨域。
# 对外部署时请按实际前端域名修改 allow_origins，不要放开 "*"。
app.add_middleware(CORSMiddleware,
                   allow_origins=["http://localhost:8501", "http://localhost:8502",
                                  "http://127.0.0.1:8501", "http://127.0.0.1:8502"],
                   allow_methods=["*"], allow_headers=["*"])

# 【新增】挂载知识库管理接口（管理员后台，与普通业务接口隔离；不影响原有5大业务接口）
from api.kb_admin import router as kb_admin_router, require_admin_token  # noqa: E402
app.include_router(kb_admin_router)

_router: Optional[RouterAgent] = None


def get_router() -> RouterAgent:
    global _router
    if _router is None:
        _router = RouterAgent()
    return _router


def _save_upload(f: UploadFile) -> str:
    suffix = Path(f.filename or "upload.txt").suffix or ".txt"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tf:
        tf.write(f.file.read())
        return tf.name


# ---------- 模式A：合同/法律文书风险审查 ----------
@app.post("/api/review", response_model=FinalOutput, summary="模式A：合同/文书风险审查")
def api_review(
    file: Optional[UploadFile] = File(None, description="上传 pdf/docx/txt 文书"),
    text: str = Form("", description="或直接粘贴文书文本"),
    our_role: str = Form("甲方", description="我方角色：甲方/乙方"),
    question: str = Form("", description="补充说明，如：我是租房的租客"),
    focus: str = Form("", description="重点关注点（可选，逗号分隔，如：违约金,押金,管辖法院）"),
):
    doc_text = text
    doc_name = "粘贴文本"
    if file is not None:
        doc_name = file.filename or doc_name
        path = _save_upload(file)
        try:
            from multi_agents import performance as perf_mod
            _t = time.perf_counter()
            doc_text = parse_document(path)
            # 【性能埋点】文档解析发生在Profiler启动之前，先记录为前置环节，请求链路计时开始后并入
            perf_mod.record_pre_stage(f"文档解析（{Path(doc_name).suffix or 'txt'}）",
                                      time.perf_counter() - _t, "parse",
                                      {"file": doc_name, "chars": len(doc_text)})
        except Exception as e:
            raise HTTPException(400, f"文档解析失败：{e}")
        finally:
            Path(path).unlink(missing_ok=True)
    if not doc_text.strip():
        raise HTTPException(400, "请上传文书文件或粘贴文书文本")
    return get_router().dispatch(question or "请审查该文书风险", mode="A",
                                 doc_name=doc_name, doc_text=doc_text, our_role=our_role, focus=focus)


@app.post("/api/review/fragment", response_model=FinalOutput, summary="模式A：单条片段重审")
def api_review_fragment(
    fragment: str = Form(..., description="要重审的合同片段原文"),
    our_role: str = Form("甲方", description="我方角色：甲方/乙方"),
    doc_name: str = Form("", description="原合同名称（可选）"),
    focus: str = Form("", description="重点关注点（可选，逗号分隔）"),
):
    """只针对该片段执行一次完整RAG+审查+Guard校验流程（供前端"重新审查本条"或接口调用）"""
    if not fragment.strip():
        raise HTTPException(400, "片段内容为空")
    doc_full = f"{doc_name}\n{fragment}" if doc_name else fragment
    return get_router().dispatch(f"请单独重新审查以下合同片段：{fragment}", mode="A",
                                 doc_name=doc_name or "合同片段",
                                 doc_text=doc_full,
                                 our_role=our_role, focus=focus)


# ---------- 模式A：批量合同审查（企业多份合同排队送审） ----------
@app.post("/api/review/batch", summary="模式A：批量合同审查（多份文件逐份送审，单份失败不影响整批）")
def api_review_batch(
    files: list[UploadFile] = File(..., description="多份合同文件 pdf/docx/txt"),
    our_role: str = Form("甲方", description="我方角色：甲方/乙方（适用于全部文件）"),
    focus: str = Form("", description="重点关注点（可选，逗号分隔，适用于全部文件）"),
    max_docs: int = Form(20, description="单批文件数上限，防失控消耗API额度"),
):
    """企业批量体检场景：逐份走完整 检索→审查→Guard 流程（串行，避免触发限流；
    单份内部仍按默认优化方案并行）。每份合同独立捕获异常，失败不影响其它文件。"""
    files = files[: max(1, max_docs)]
    results = []
    for f in files:
        doc_name = f.filename or "未命名"
        item = {"doc_name": doc_name, "ok": False}
        path = _save_upload(f)
        try:
            doc_text = parse_document(path)
            if not doc_text.strip():
                item["error"] = "文档内容为空"
            else:
                out = get_router().dispatch("请审查该文书风险", mode="A",
                                            doc_name=doc_name, doc_text=doc_text,
                                            our_role=our_role, focus=focus)
                if out.business_mode == "BLOCKED":
                    item["error"] = (out.data or {}).get("reply", "输入被安全过滤拦截")
                elif not out.guard.passed:
                    item["error"] = out.guard.message or "审查未通过校验"
                else:
                    data = out.data or {}
                    summary = data.get("risk_summary") or {}
                    item.update(ok=True,
                                grade=(data.get("fairness") or {}).get("grade", ""),
                                total=summary.get("total", len(data.get("clauses") or [])),
                                high=summary.get("high", 0), medium=summary.get("medium", 0),
                                low=summary.get("low", 0),
                                cache_hit=bool(data.get("cache_hit")),
                                report=out.model_dump())
        except ReviewBlockedError as e:
            item["error"] = str(e)
        except Exception as e:
            from multi_agents.contract_review import _error_log
            _error_log("批量审查单份失败", f"{doc_name}: {e}")
            item["error"] = "该文档审查异常，请单独重试"
        finally:
            Path(path).unlink(missing_ok=True)
        results.append(item)

    ok_items = [r for r in results if r["ok"]]
    return {
        "batch_summary": {
            "total": len(results), "ok": len(ok_items),
            "failed": len(results) - len(ok_items),
            "total_high": sum(r.get("high", 0) for r in ok_items),
            "total_medium": sum(r.get("medium", 0) for r in ok_items),
            "total_low": sum(r.get("low", 0) for r in ok_items),
        },
        "results": results,
        "disclaimer": config.DISCLAIMER,
    }


# ---------- 模式B：案情咨询+维权路线 ----------
@app.post("/api/consult", response_model=FinalOutput, summary="模式B：案情咨询+维权行动路线")
def api_consult(case_text: str = Form(..., description="案情描述")):
    return get_router().dispatch(case_text, mode="B")


# ---------- 模式C：文书初稿生成 ----------
@app.post("/api/draft", response_model=FinalOutput, summary="模式C：法律文书初稿生成")
def api_draft(
    doc_type: str = Form("起诉状", description="起诉状/答辩状/借条/离职申请书/调解申请书"),
    facts: str = Form(..., description="案件事实与要素"),
):
    return get_router().dispatch(facts, mode="C", doc_type=doc_type)


@app.post("/api/draft/export", summary="模式C：导出docx")
def api_draft_export(title: str = Form(...), body: str = Form(...)):
    from docx import Document
    doc = Document()
    doc.add_heading(title, level=1)
    for para in body.split("\n"):
        doc.add_paragraph(para)
    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{title}.docx"})


# ---------- 模式D：合规体检 ----------
@app.post("/api/compliance", response_model=FinalOutput, summary="模式D：个人/企业合规体检")
def api_compliance(
    scenario: str = Form(..., description="业务/生活场景描述"),
    subject_type: str = Form("personal", description="personal/enterprise"),
):
    return get_router().dispatch(scenario, mode="D", subject_type=subject_type)


# ---------- 模式E：法条通俗科普 ----------
@app.post("/api/qa", response_model=FinalOutput, summary="模式E：法条通俗科普问答")
def api_qa(question: str = Form(...)):
    return get_router().dispatch(question, mode="E")


# ---------- 知识库导入（预留人工导入接口） ----------
@app.post("/api/ingest", summary="导入法律文件到统一RAG知识库")
def api_ingest(files: list[UploadFile] = File(...)):
    """人工上传法律条文txt/docx/pdf，构建统一知识库索引（判例用 /api/ingest/precedents）。"""
    from legal_rag.ingest import parse_law_text
    from legal_rag.retriever import get_rag
    chunks = []
    for f in files:
        path = _save_upload(f)
        try:
            text = parse_document(path)
            chunks.extend(parse_law_text(text, default_law=f.filename or "未命名"))
        finally:
            Path(path).unlink(missing_ok=True)
    if not chunks:
        raise HTTPException(400, "未解析出任何法条内容")
    rag = get_rag()
    try:
        rag.build(chunks)
    except Exception as e:
        # 【P0-续-4】并发写锁冲突转友好提示（其余异常照常透出业务信息）
        raise HTTPException(409, str(e) if "正在执行知识库更新" in str(e) else f"索引重建失败：{e}")
    return {"imported_chunks": len(chunks), "total_chunks": len(rag.chunks)}


@app.post("/api/ingest/precedents", summary="预留：导入公开司法判例")
def api_ingest_precedents(precedents: list[dict]):
    from legal_rag.ingest import import_precedents
    from legal_rag.retriever import get_rag
    new_chunks = import_precedents(precedents)
    rag = get_rag()
    try:
        rag.build(rag.chunks + new_chunks)
    except Exception as e:
        raise HTTPException(409, str(e) if "正在执行知识库更新" in str(e) else f"索引重建失败：{e}")
    return {"imported_precedents": len(new_chunks), "total_chunks": len(rag.chunks)}


@app.get("/api/health")
def health():
    from legal_rag.retriever import get_rag
    rag = get_rag()
    return {"status": "ok", "knowledge_base_chunks": len(rag.chunks),
            "llm_offline": not bool(config.LLM_API_KEY), "disclaimer": config.DISCLAIMER}


# ---------- 【性能诊断】最近一次审查的全链路耗时诊断 + 优化方案选择 ----------
@app.get("/api/perf/last", summary="最近一次审查的全链路耗时诊断（各环节耗时/瓶颈/自动生成的优化方案）")
async def perf_last():
    from multi_agents import performance as perf_mod
    return {"analysis": perf_mod.last_analysis()}


@app.get("/api/perf/plan", summary="查询当前启用的优化方案（default=原始完整默认模式）")
async def perf_plan_get():
    from multi_agents import perf_tuning
    return {"active": perf_tuning.active_plan(),
            "valid_keys": sorted(perf_tuning.VALID_KEYS)}


@app.post("/api/perf/plan", summary="选择启用的优化方案（对后续审查请求生效；可随时切回default）")
def perf_plan_set(plan_id: str = Form(...), title: str = Form(""),
                        keys: str = Form("", description="逗号分隔的优化开关，如 rag_parallel,disable_reranker"),
                        _admin: None = Depends(require_admin_token)):
    from multi_agents import perf_tuning
    key_list = [k.strip() for k in keys.split(",") if k.strip()] if keys else []
    saved = perf_tuning.set_plan(plan_id, title, key_list)
    return {"active": saved}
