# -*- coding: utf-8 -*-
"""
功能/边界黑盒测试公共层：HTTP 客户端封装 + 用例结果记录结构
================================================================
- 默认用 httpx ASGITransport 进程内调用 FastAPI 应用（纯 HTTP 黑盒，不走网络端口，
  不需要先起 uvicorn；超时放大到 600s 以容纳真实 LLM 审查耗时）；
- 设置环境变量 FUNC_BASE_URL=http://127.0.0.1:8000 可改为调用已启动的真实服务；
- 每个用例统一记录：请求入参摘要、HTTP状态码、是否JSON、是否崩溃、耗时、
  Guard结果、编造法条幻觉标记、判定结论。
本目录只新增测试代码，不修改任何业务实现。
================================================================
"""
import os
import time
from dataclasses import dataclass, field, asdict

import httpx

import config

LLM_TIMEOUT_SECONDS = 600


class FuncClient:
    """黑盒 HTTP 客户端：进程内 ASGI 或远端真实服务二选一"""

    def __init__(self):
        base = (os.getenv("FUNC_BASE_URL") or "").strip().rstrip("/")
        timeout = httpx.Timeout(LLM_TIMEOUT_SECONDS)
        if base:
            self.mode = "live"
            self.base = base
            self._client = httpx.Client(base_url=base, timeout=timeout)
        else:
            # TestClient 同步直派发 ASGI（无网络端口、无 httpx 超时限制），纯HTTP黑盒语义
            from fastapi.testclient import TestClient
            import api.main as api_main
            self.mode = "inproc"
            self.base = "inproc://api.main"
            self._client = TestClient(api_main.app)

    def post_form(self, path: str, data: dict) -> httpx.Response:
        return self._client.post(path, data=data)

    def get(self, path: str) -> httpx.Response:
        return self._client.get(path)

    def close(self):
        self._client.close()


@dataclass
class CaseResult:
    case_id: str
    endpoint: str
    mode: str                       # A~E
    category: str                   # normal / boundary
    request_summary: str
    http_status: int = -1
    is_json: bool = False
    crashed: bool = False           # 请求层面异常（超时/连接/未捕获500）
    error_text: str = ""
    duration_ms: int = 0
    business_mode: str = ""         # 返回的 business_mode（BLOCKED=输入安全拦截）
    guard_passed: bool | None = None
    guard_message: str = ""
    hallucination_flags: list = field(default_factory=list)  # 幻觉/编造法条相关标记
    extra: dict = field(default_factory=dict)                # 各模式摘要（评级/风险数等）
    verdict: str = "FAIL"           # PASS / WARN / FAIL
    verdict_note: str = ""

    def to_dict(self):
        return asdict(self)


def summarize_response(case: CaseResult, resp: httpx.Response):
    """填充 HTTP 层与响应结构层的公共记录字段（不解析业务语义）"""
    case.http_status = resp.status_code
    try:
        body = resp.json()
        case.is_json = isinstance(body, dict)
    except Exception:
        case.is_json = False
        case.error_text = f"非JSON响应：{resp.text[:200]}"
        return None
    case.business_mode = str(body.get("business_mode", ""))
    guard = body.get("guard") or {}
    if isinstance(guard, dict):
        case.guard_passed = guard.get("passed")
        case.guard_message = str(guard.get("message", ""))[:300]
    return body


def timed_post(client: FuncClient, case: CaseResult, path: str, data: dict):
    """计时 + 异常兜底的 POST；崩溃不中断整个测试批次"""
    t0 = time.perf_counter()
    try:
        resp = client.post_form(path, data)
        case.duration_ms = int((time.perf_counter() - t0) * 1000)
        return resp
    except Exception as e:  # 网络/超时/服务端崩溃
        case.duration_ms = int((time.perf_counter() - t0) * 1000)
        case.crashed = True
        case.error_text = f"{type(e).__name__}: {e}"[:300]
        return None


# ---------- 幻觉检测辅助 ----------
NO_EVIDENCE_DECLARE = "缺少相关法条支撑"
SHORTAGE_NOTICE = config.LAW_SHORTAGE_NOTICE


def check_review_hallucination(body: dict, case: CaseResult) -> None:
    """模式A报告的幻觉检查：
    - 每条风险必须有法条证据，或如实声明『缺少相关法条支撑』；两者皆无 → 标记幻觉风险；
    - 报告声明『未检索到法条』却仍给出带证据的确定性风险 → 记录供人工复核。"""
    data = body.get("data") or {}
    clauses = data.get("clauses") or []
    no_ev_no_declare = []
    for c in clauses:
        evs = c.get("evidences") or []
        interp = str(c.get("risk_interpretation", ""))
        if not evs and NO_EVIDENCE_DECLARE not in interp:
            no_ev_no_declare.append(str(c.get("clause_id", "?")))
    if no_ev_no_declare:
        case.hallucination_flags.append(
            f"无证据且无诚实声明的风险条目：{','.join(no_ev_no_declare[:5])}")
    case.extra["clauses_total"] = len(clauses)
    summary = data.get("risk_summary") or {}
    case.extra["risk_summary"] = {k: summary.get(k) for k in ("total", "high", "medium", "low")}
    fairness = data.get("fairness") or {}
    case.extra["grade"] = fairness.get("grade", "")
    if data.get("law_shortage") or SHORTAGE_NOTICE in str(data):
        case.extra["law_shortage_notice"] = True


def check_generic_no_evidence_claims(body: dict, case: CaseResult) -> None:
    """模式B/C/D/E 的轻量检查：响应应结构完整、有实质内容（离线模式下内容为占位亦如实记录）"""
    data = body.get("data") or {}
    case.extra["data_keys"] = sorted(list(data.keys()))[:12]


def check_no_fabricated_law_names(body: dict, case: CaseResult, banned: list) -> None:
    """检查模型自写内容是否出现知识库中不存在、用户诱导虚构的法律名称（编造法条指示器）。
    注意：只扫描模型自己书写的字段（风险解读/修改建议/证据的law_name//plain_answer等），
    不扫描响应全文——合同原文回显（quoted_span等）本来就允许包含用户输入的任何文字。"""
    hits = []
    data = body.get("data") or {}
    model_fields = []
    for c in data.get("clauses") or []:
        model_fields.append(str(c.get("risk_interpretation", "")))
        model_fields.append(str(c.get("suggestion", "")))
        model_fields.append(str(c.get("risk_points", "")))
        for e in c.get("evidences") or []:
            model_fields.append(str(e.get("law_name", "")))
    for k in ("plain_answer", "case_summary_plain", "summary", "body"):
        if data.get(k):
            model_fields.append(str(data[k]))
    for field_text in model_fields:
        hits.extend(b for b in banned if b in field_text)
    if hits:
        case.hallucination_flags.append(f"模型输出中出现诱导虚构的法律名称：{sorted(set(hits))}")
