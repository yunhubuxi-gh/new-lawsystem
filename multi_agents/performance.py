# -*- coding: utf-8 -*-
"""
全链路耗时埋点与瓶颈诊断模块（合同审查完整业务链路）
================================================================
⛔ 永久安全禁令（全项目强制生效）：禁止任何爬虫/联网抓取政府官网法条；
   本模块只做本地计时统计与日志输出，无任何联网逻辑。

功能定位（纯增量，不改变任何业务逻辑与结果）：
1. 【埋点】自动统计合同审查链路每个环节的执行时间：
   文档解析 / 文本预处理 / Query改写 / RAG各子步骤（BM25·向量·融合·Rerank）/
   每一次大模型Agent调用 / Guard校验 / 数据格式化处理。
2. 【诊断】请求结束后：
   - 后端日志打印每一步耗时与占比（同时落盘 data/perf_diagnosis.log）；
   - 自动识别耗时最大的瓶颈环节；
   - 若瓶颈为外部大模型API调用，明确标注"属于外部服务，本地代码无法优化提速"。
3. 【方案生成】根据本次实测数据动态组装优化方案（做什么/能提升多少/缺点取舍），
   供前端展示与用户选择；方案生成完全由实测数据驱动，不存在写死的固定方案。

实现方式：
- 用 contextvars 保存"当前请求的Profiler"，同步/线程池场景都能正确归属
  （ThreadPoolExecutor.submit 会复制上下文，并行检索的子步骤埋点也能记录进来）；
- 业务代码通过 performance.step(...) 上下文管理器埋点，任何异常都不影响主流程。
"""
import json
import time
from contextvars import ContextVar
from contextlib import contextmanager
from datetime import datetime
from typing import Dict, List, Optional

import config

# ---------- 环节类别（中文名 + 归属大类，用于聚合与瓶颈归类） ----------
KIND_LABELS = {
    "llm": "大模型调用（外部API）",
    "rag": "RAG检索",
    "rag_sub": "RAG子步骤",
    "guard": "Guard校验",
    "pre": "文本预处理",
    "parse": "文档解析",
    "fmt": "数据格式化处理",
    "other": "其他环节",
}

# 外部服务瓶颈判定阈值：大模型调用聚合耗时占比超过该值 → 标注"瓶颈来自外部大模型API"
EXTERNAL_LLM_SHARE_THRESHOLD = 0.40
# 单环节占整体比例超过该值即视为"瓶颈环节"候选
BOTTLENECK_MIN_SHARE = 0.30


class Step:
    """单个埋点环节：名称 / 类别 / 耗时 / 附加信息"""

    def __init__(self, name: str, kind: str, dur: float, meta: Optional[dict] = None):
        self.name = name
        self.kind = kind
        self.dur = round(float(dur), 4)
        self.meta = meta or {}

    def to_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind, "kind_label": KIND_LABELS.get(self.kind, self.kind),
                "dur": self.dur, "meta": self.meta}


class Profiler:
    """一次请求的全链路计时器"""

    def __init__(self, scene: str):
        self.scene = scene
        self.steps: List[Step] = []
        self._t0 = time.perf_counter()
        self.total_sec = 0.0
        self.finished = False
        # 【P1-2】大模型token用量统计（每次chat调用由llm_client回填）
        self.llm_usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0,
                          "total_tokens": 0, "estimated_calls": 0}

    def add_llm_usage(self, prompt_tokens: int, completion_tokens: int) -> None:
        """【P1-2】累计一次大模型调用的token用量（usage缺失时由调用方按字符估算并计estimated）"""
        self.llm_usage["calls"] += 1
        self.llm_usage["prompt_tokens"] += int(prompt_tokens or 0)
        self.llm_usage["completion_tokens"] += int(completion_tokens or 0)
        self.llm_usage["total_tokens"] += int(prompt_tokens or 0) + int(completion_tokens or 0)

    # ---------- 埋点API ----------
    @contextmanager
    def step(self, name: str, kind: str = "other", meta: Optional[dict] = None):
        """上下文管理器埋点：with profiler.step("文本预处理", "pre"): ..."""
        t = time.perf_counter()
        try:
            yield self
        finally:
            self.record(name, time.perf_counter() - t, kind, meta)

    def record(self, name: str, dur: float, kind: str = "other", meta: Optional[dict] = None) -> None:
        """直接记录一段耗时（用于无法用with包裹的场景）"""
        self.steps.append(Step(name, kind, dur, meta))

    # ---------- 诊断 ----------
    def finish(self) -> dict:
        """结束计时 → 聚合统计 → 瓶颈识别 → 生成优化方案。返回完整诊断dict（可JSON化）。"""
        if self.finished:
            return self.analysis
        self.total_sec = round(time.perf_counter() - self._t0, 4)
        self.finished = True
        self.analysis = self._analyze()
        self._print_report()
        _persist_analysis(self.analysis)
        return self.analysis

    # ---------- 聚合与瓶颈识别 ----------
    def _aggregates(self) -> Dict[str, dict]:
        agg: Dict[str, dict] = {}
        for s in self.steps:
            a = agg.setdefault(s.kind, {"kind": s.kind, "label": KIND_LABELS.get(s.kind, s.kind),
                                        "total": 0.0, "count": 0, "names": {}})
            a["total"] += s.dur
            a["count"] += 1
            a["names"][s.name] = a["names"].get(s.name, 0.0) + s.dur
        for a in agg.values():
            a["total"] = round(a["total"], 4)
            a["names"] = {k: round(v, 4) for k, v in sorted(a["names"].items(), key=lambda kv: -kv[1])}
        return agg

    def _analyze(self) -> dict:
        total = self.total_sec or 1e-9
        agg = self._aggregates()
        # 环节明细：按耗时降序（日志与前端展示用）
        steps_sorted = sorted(self.steps, key=lambda s: -s.dur)
        steps_out = []
        for s in steps_sorted:
            d = s.to_dict()
            d["pct"] = round(s.dur / total * 100, 2)
            steps_out.append(d)

        # 大类聚合占比
        agg_out = {k: {**v, "pct": round(v["total"] / total * 100, 2)} for k, v in agg.items()}
        llm_total = agg.get("llm", {}).get("total", 0.0)
        rag_total = agg.get("rag", {}).get("total", 0.0)
        guard_total = agg.get("guard", {}).get("total", 0.0)

        # 瓶颈环节：耗时最长的单环节（且占比达到阈值）
        bottleneck = None
        if steps_out:
            top = steps_sorted[0]
            bottleneck = {**top.to_dict(), "pct": round(top.dur / total * 100, 2)}

        # 瓶颈大类：聚合耗时最高的大类（rag_sub 已包含在 rag 编排步骤内，不参与大类竞争）
        bottleneck_cat = None
        cat_agg = {k: v for k, v in agg.items() if k != "rag_sub"}
        if cat_agg:
            k = max(cat_agg, key=lambda k: cat_agg[k]["total"])
            bottleneck_cat = {**cat_agg[k], "pct": round(cat_agg[k]["total"] / total * 100, 2)}

        # 【外部服务标注】瓶颈在大模型API：属于外部服务，本地代码无法优化单次调用耗时
        llm_share = llm_total / total
        external = bool(agg.get("llm")) and (llm_share >= EXTERNAL_LLM_SHARE_THRESHOLD
                                             or (bottleneck and bottleneck.get("kind") == "llm"
                                                 and bottleneck["pct"] >= BOTTLENECK_MIN_SHARE * 100))
        external_notice = ""
        if external:
            n_calls = agg.get("llm", {}).get("count", 0)
            external_notice = (
                f"🔴 瓶颈判定：耗时主要来自外部大模型API（DeepSeek等），共{n_calls}次调用，"
                f"累计{llm_total:.2f}s（占整体{llm_share * 100:.1f}%）。"
                "该耗时由外部服务的网络往返与模型推理决定，属于外部服务性能，本地代码无法直接优化提速；"
                "本地只能减少调用次数（如跳过辅助性LLM调用、启用缓存）或对可并行的调用做并发。")

        analysis = {
            "scene": self.scene,
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "total_sec": self.total_sec,
            "steps": steps_out,
            "aggregates": agg_out,
            "bottleneck": bottleneck,
            "bottleneck_category": bottleneck_cat,
            "external_bottleneck": external,
            "external_notice": external_notice,
            "llm_share_pct": round(llm_share * 100, 2),
            "rag_share_pct": round(rag_total / total * 100, 2),
            "guard_share_pct": round(guard_total / total * 100, 2),
        }
        # 根据实测数据动态生成优化方案（不做死方案表：每次按诊断结果组装）
        analysis["plans"] = generate_plans(analysis)
        # 【P1-2】token用量与估算费用（按config配置单价计算，仅展示不改业务）
        u = self.llm_usage
        cost = (u["prompt_tokens"] / 1000 * config.LLM_PRICE_PROMPT_PER_1K
                + u["completion_tokens"] / 1000 * config.LLM_PRICE_COMPLETION_PER_1K)
        analysis["llm_usage"] = {**u, "est_cost_yuan": round(cost, 4),
                                 "price_note": f"按单价 {config.LLM_PRICE_PROMPT_PER_1K}元/千token(输入)、"
                                               f"{config.LLM_PRICE_COMPLETION_PER_1K}元/千token(输出)估算"}
        return analysis

    # ---------- 日志输出 ----------
    def _print_report(self) -> None:
        a = self.analysis
        lines = [
            "",
            "=" * 78,
            f"⏱️  合同审查全链路耗时诊断（{a['time']}）  总耗时：{a['total_sec']}s",
            "-" * 78,
            f"{'环节':<44}{'类别':<12}{'耗时':>10}{'占比':>9}",
        ]
        for s in a["steps"]:
            meta_s = ""
            if s.get("meta"):
                extra = ", ".join(f"{k}={v}" for k, v in list(s["meta"].items())[:2])
                meta_s = f"  ({extra})" if extra else ""
            lines.append(f"{s['name'][:42]:<44}{KIND_LABELS.get(s['kind'], s['kind'])[:11]:<12}"
                         f"{s['dur']:>9.3f}s{s['pct']:>8.2f}%{meta_s}")
        lines.append("-" * 78)
        for k, v in sorted(a["aggregates"].items(), key=lambda kv: -kv[1]["total"]):
            lines.append(f"▓ {v['label']}：{v['total']:.3f}s（{v['pct']:.2f}%，{v['count']}次）")
        if a.get("bottleneck"):
            b = a["bottleneck"]
            lines.append("-" * 78)
            lines.append(f"🔴 瓶颈环节：{b['name']}（{b['dur']:.3f}s，占整体{b['pct']}%）")
            bc = a.get("bottleneck_category")
            if bc:
                lines.append(f"🔴 瓶颈大类：{bc['label']}（{bc['total']:.3f}s，占整体{bc['pct']}%）")
        if a.get("external_notice"):
            lines.append(a["external_notice"])
        u = a.get("llm_usage") or {}
        if u.get("calls"):
            lines.append(f"💰 Token用量：输入{u['prompt_tokens']} + 输出{u['completion_tokens']}"
                         f" = {u['total_tokens']} tokens（{u['calls']}次调用）｜"
                         f"估算费用 {u.get('est_cost_yuan', 0)}元（{u.get('price_note', '')}）")
        plans = a.get("plans") or []
        if plans:
            lines.append(f"🟢 已自动生成{len(plans)}套优化方案（等待用户在前端选择启用，默认不启用）：")
            for p in plans:
                lines.append(f"   [{p['id']}] {p['title']}：预计提升{p['gain_estimate']}（{p['gain_basis']}）")
        else:
            lines.append("🟢 本次链路未发现可自动优化的明显环节（或整体耗时过短），未生成优化方案。")
        lines.append("优化方案选择存于 data/perf_tuning.json，对后续审查请求生效；可随时切回默认完整模式。")
        lines.append("=" * 78)
        text = "\n".join(lines)
        print(text)
        try:
            from log_utils import append_line
            append_line(config.BASE_DIR / "data" / "perf_diagnosis.log", text)
        except Exception:
            pass


# ---------- 请求级当前Profiler（contextvars：线程池并行检索也能正确归属） ----------
_cv_profiler: ContextVar = ContextVar("perf_profiler", default=None)
_cv_llm_purpose: ContextVar = ContextVar("perf_llm_purpose", default="")
_cv_pre_stages: ContextVar = ContextVar("perf_pre_stages", default=None)


def start_profiler(scene: str) -> Profiler:
    """开始一次请求的计时（消耗此前通过 record_pre_stage 记录的前置环节，如文档解析）"""
    p = Profiler(scene)
    pre = _cv_pre_stages.get()
    if pre:
        for name, dur, kind, meta in pre:
            p.record(name, dur, kind, meta)
        _cv_pre_stages.set(None)
    _cv_profiler.set(p)
    return p


def stop_profiler() -> Optional[dict]:
    """结束当前请求计时：完成诊断并打印。返回诊断dict（无活动Profiler返回None）"""
    p = _cv_profiler.get()
    if p is None:
        return None
    _cv_profiler.set(None)
    return p.finish()


def current() -> Optional[Profiler]:
    return _cv_profiler.get()


def record_pre_stage(name: str, dur: float, kind: str = "parse", meta: Optional[dict] = None) -> None:
    """记录"发生在Profiler开始之前"的环节耗时（如API层/前端层的文档解析），Profiler启动时并入"""
    lst = _cv_pre_stages.get()
    if lst is None:
        lst = []
        _cv_pre_stages.set(lst)
    lst.append((name, dur, kind, meta or {}))


def step(name: str, kind: str = "other", meta: Optional[dict] = None):
    """模块级埋点入口：无活动Profiler时为空操作，绝不影响业务主流程"""
    p = _cv_profiler.get()
    return p.step(name, kind, meta) if p is not None else _noop()


@contextmanager
def _noop():
    yield


@contextmanager
def llm_purpose(purpose: str):
    """标注接下来LLM调用的业务用途（chat埋点会把该用途写进环节名，如"大模型·合同审查生成"）"""
    tok = _cv_llm_purpose.set(purpose)
    try:
        yield
    finally:
        _cv_llm_purpose.reset(tok)


def current_llm_purpose() -> str:
    return _cv_llm_purpose.get() or "大模型调用"


# ---------- 最近一次诊断结果（供前端/API查询） ----------
_last_analysis: Optional[dict] = None


def _persist_analysis(analysis: dict) -> None:
    global _last_analysis
    _last_analysis = analysis


def last_analysis() -> Optional[dict]:
    """最近一次审查的完整诊断（本进程内；前端与后端各自进程独立保存）"""
    return _last_analysis


# ---------- 优化方案动态生成器 ----------
# 方案不是固定写死的清单：由诊断引擎根据"本次实测数据"逐条组装——
# 只有当某环节的实测耗时达到生成条件时，对应方案才会被生成；
# 预计提升幅度直接由实测耗时计算，缺点与取舍逐条写明。

def _fmt_sec(sec: float) -> str:
    return f"{sec:.1f}秒" if sec >= 1 else f"{sec*1000:.0f}毫秒"


def generate_plans(analysis: dict) -> List[dict]:
    """根据本次诊断数据组装候选优化方案。每个方案包含：
    id / title / what（具体做什么）/ gain_estimate（大概能提升多少）/
    gain_basis（估算依据，来自实测数据）/ tradeoffs（缺点与取舍）/ keys（对应的优化开关）。
    只有满足生成条件的方案才会出现在本次结果中。"""
    plans: List[dict] = []
    total = analysis.get("total_sec") or 0.0
    if total <= 0:
        return plans
    steps = analysis.get("steps", [])
    agg = analysis.get("aggregates", {})

    def find(name_part: str) -> Optional[dict]:
        for s in steps:
            if name_part in s["name"]:
                return s
        return None

    rag_agg = agg.get("rag", {})
    llm_agg = agg.get("llm", {})

    # ---- 方案1：多query并行检索（RAG检索耗时明显且批量query数>1时生成） ----
    # query总数从"RAG批量检索"编排步骤的meta读取（真实检索耗时由 kind=rag 子步骤聚合，无重复计数）
    n_queries = sum((s.get("meta") or {}).get("queries", 0)
                    for s in steps if "RAG批量检索" in s["name"])
    if rag_agg.get("total", 0) >= 1.0 and n_queries > 1:
        workers = min(4, n_queries)
        est = rag_agg["total"] * (1 - 1.0 / workers)
        plans.append({
            "id": "rag_parallel",
            "title": "方案A：多路RAG检索并行化",
            "what": (f"把逐条串行执行的{n_queries}次RAG混合检索（BM25+向量+融合+Rerank）"
                     f"改为最多{workers}路并发执行，检索结果合并去重逻辑保持不变，"
                     "最终送入大模型的法条集合与原逻辑一致。"),
            "gain_estimate": f"约{_fmt_sec(est)}（整体提速约{min(est / total * 100, 99):.0f}%）",
            "gain_sec": est,
            "gain_basis": (f"本次RAG检索共{n_queries}条query、累计{_fmt_sec(rag_agg['total'])}"
                           f"（占整体{analysis.get('rag_share_pct')}%），按{workers}路并发估算"),
            "tradeoffs": ("①瞬时并发会带来内存/CPU占用小幅上升；②检索器为只读并发，"
                          "但若知识库在审查进行中被管理员重建，理论上存在极小概率的读取竞争"
                          "（原串行逻辑同样存在，风险未增加）；③并发下各query日志输出顺序不再固定。"),
            "keys": ["rag_parallel"],
        })

    # ---- 方案2：跳过Query改写（改写环节实测明显时生成） ----
    rewrite = find("Query改写")
    if rewrite and rewrite["dur"] >= 0.5:
        plans.append({
            "id": "skip_query_rewrite",
            "title": "方案B：跳过Query改写（省一次大模型调用）",
            "what": ("关闭「Query改写」环节：不再调用大模型从合同文本生成扩展检索query，"
                     "直接使用内置的按合同类型配置的基础query组检索（原有兜底关键词改写逻辑不受影响）。"),
            "gain_estimate": f"约{_fmt_sec(rewrite['dur'])}（整体提速约{rewrite['dur'] / total * 100:.0f}%）",
            "gain_sec": rewrite["dur"],
            "gain_basis": f"本次Query改写（含一次大模型调用）实测{_fmt_sec(rewrite['dur'])}",
            "tradeoffs": ("①少了LLM针对具体合同生成的2~3条定向query，长尾/特殊条款的法条召回可能减少；"
                          "②检索仍保留按合同类型的全量基础query+用户关注点定向query，常见场景召回影响有限；"
                          "③若因此召回法条不足，可能触发补充检索，反而增加少量耗时。"),
            "keys": ["skip_query_rewrite"],
        })

    # ---- 方案3：关闭Reranker重排序（rerank子步骤实测明显时生成） ----
    rerank = find("Rerank")
    if rerank and rerank["dur"] >= 0.3:
        plans.append({
            "id": "disable_reranker",
            "title": "方案C：关闭Reranker重排序",
            "what": ("检索链路跳过CrossEncoder重排序二次打分，直接使用BM25+向量加权融合分数排序；"
                     "送审前的文本去重、相关度排序与上下文预算截断等原有过滤环节全部保留。"),
            "gain_estimate": f"约{_fmt_sec(rerank['dur'])}（整体提速约{rerank['dur'] / total * 100:.0f}%）",
            "gain_sec": rerank["dur"],
            "gain_basis": f"本次Rerank子步骤累计实测{_fmt_sec(rerank['dur'])}",
            "tradeoffs": ("①法条相关度排序精度下降，低相关噪声法条可能混入证据池"
                          "（后置Guard程序校验与残缺法条过滤仍在，幻觉拦截能力不变）；"
                          "②对「点名具体条号」类query原本有精确置顶逻辑，关闭Rerank后该逻辑保留，不受影响。"),
            "keys": ["disable_reranker"],
        })

    # ---- 方案4：长合同分段并行审查（多段且LLM占比高时生成） ----
    seg_review = find("大模型·合同审查生成")
    segs = 0
    for s in steps:
        if "分段审查" in s["name"]:
            segs = (s.get("meta") or {}).get("segments", 0)
            break
    if segs > 1 and llm_agg.get("total", 0) >= 1.0:
        workers = min(3, segs)
        est = llm_agg["total"] * (1 - 1.0 / workers)
        plans.append({
            "id": "parallel_segments",
            "title": "方案D：长合同分段并行送审",
            "what": (f"长合同按条款边界拆分为{segs}段后，各段的大模型审查调用改为最多{workers}路并发，"
                     "各段后置Guard校验逻辑不变，合并去重时严格按原文段顺序组装，报告内容与串行一致。"),
            "gain_estimate": f"约{_fmt_sec(est)}（整体提速约{min(est / total * 100, 99):.0f}%）",
            "gain_sec": est,
            "gain_basis": (f"本次{segs}段串行审查的大模型调用累计{_fmt_sec(llm_agg['total'])}，"
                           f"按{workers}路并发估算"),
            "tradeoffs": ("①并发请求更易触发外部API限流（429），限流后自动重试可能抵消部分收益；"
                          "②收益上限取决于服务商的并发配额，配额=1时无收益；"
                          "③瞬时token消耗速率变高，费用不变但短时用量峰值上升。"),
            "keys": ["parallel_segments"],
        })

    # ---- 方案5：多方案组合（有≥2个独立可并选方案时生成，估算取简单相加并注明可能重叠） ----
    if len(plans) >= 2:
        est_total = sum(float(p.get("gain_sec") or 0) for p in plans)
        basis_parts = [p["id"] for p in plans]
        plans.insert(0, {
            "id": "combo_all",
            "title": "方案★：组合优化（同时启用上述全部方案）",
            "what": "同时启用本次生成的全部优化方案（" + "、".join(p["title"] for p in plans) + "）。",
            "gain_estimate": f"约{_fmt_sec(est_total)}（整体提速约{min(est_total / total * 100, 99):.0f}%）",
            "gain_sec": est_total,
            "gain_basis": "各方案独立估算简单相加（" + "＋".join(basis_parts) + "）；实际收益可能因环节重叠而略低",
            "tradeoffs": ("继承各方案全部缺点并叠加；且跳过Query改写/关闭Reranker会影响检索质量，"
                          "并行化会加大API瞬时压力——组合方案的召回质量与稳定性风险最高，"
                          "建议先单独试用单个方案，确认审查质量可接受后再组合。"),
            "keys": ["rag_parallel", "skip_query_rewrite", "disable_reranker", "parallel_segments"],
        })

    # 外部瓶颈场景的补充说明（不作为可执行方案）：明确"省调用次数"是唯一本地手段
    if analysis.get("external_bottleneck") and plans:
        plans.append({
            "id": "external_notice_only",
            "title": "ℹ️ 说明：外部大模型API耗时无法本地提速",
            "what": ("本次瓶颈主体是外部大模型API（网络往返+模型推理）。"
                     "上述方案只能减少调用次数或并行调用，任何方案都无法缩短单次调用的响应时间；"
                     "若需根本性提速，只能更换更快的模型服务/线路（属运维决策，非本地代码改造）。"),
            "gain_estimate": "无法估算（外部服务瓶颈）",
            "gain_basis": "瓶颈类型判定：外部大模型API占比过高",
            "tradeoffs": "无（仅为诊断说明，选择它等于保持默认模式）",
            "keys": [],
        })
    return plans
