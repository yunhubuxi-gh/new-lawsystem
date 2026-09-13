# -*- coding: utf-8 -*-
"""
任务调度 Router Agent：接收用户输入 → 安全过滤 → 识别业务模式 →
RAG统一检索 → 分发专业Agent → 汇总 → 【强制】交给Guard校验（驳回则重检索重生成）。
================================================================
硬性规则：任何输出不允许绕过Guard校验；Guard驳回后最多重试 GUARD_MAX_RETRIES 次，
每次重试都会重新检索RAG扩充证据池。
"""
import time
from typing import Optional

import config
from legal_rag.retriever import get_rag
from llm_client import get_llm
from multi_agents.base_agent import NO_EVIDENCE_NOTICE
from multi_agents.civil_agent import CivilAgent
from multi_agents.labor_agent import LaborAgent
from multi_agents.criminal_agent import CriminalAgent
from multi_agents.admin_compliance_agent import AdminComplianceAgent
from multi_agents.guard_check_agent import GuardCheckAgent
from multi_agents.safety import is_unsafe_input, UNSAFE_REPLY
from multi_agents.schemas import FinalOutput, GuardCheckResult

MODE_PROMPT = """你是任务调度路由Agent。根据用户输入判断业务模式，只输出JSON：
{"mode":"A|B|C|D|E","domain":"civil|labor|criminal|admin|mixed","reason":"..."}
模式定义：
A=用户上传了合同/法律文书要求审查；B=描述纠纷案情寻求咨询与维权路线；
C=要求生成法律文书（起诉状/借条/答辩状等）；D=要求合规体检；E=法律名词/场景科普问答。"""


CN_DIGITS = "零一二三四五六七八九"


def _cn_num(n: int) -> str:
    """1-99整数转中文数字（合同条款编号用）"""
    if n <= 10:
        return CN_DIGITS[n] if n < 10 else "十"
    tens, ones = divmod(n, 10)
    s = ("" if tens == 1 else CN_DIGITS[tens]) + "十"
    return s + (CN_DIGITS[ones] if ones else "")


class RouterAgent:
    def __init__(self):
        self.rag = get_rag()
        self.llm = get_llm()
        self.civil = CivilAgent()
        self.labor = LaborAgent()
        self.criminal = CriminalAgent()
        self.admin = AdminComplianceAgent()
        self.guard = GuardCheckAgent()  # 最高优先级强制关卡

    # ---------- 模式识别 ----------
    def detect_mode(self, user_input: str, doc_text: str = "", hint: Optional[str] = None) -> str:
        if hint in {"A", "B", "C", "D", "E"}:
            return hint  # 前端/接口显式指定优先
        from multi_agents import performance as perf_mod
        with perf_mod.llm_purpose("大模型·模式识别"):
            raw = self.llm.chat_safe(MODE_PROMPT, user_input[:2000])
        import re, json
        m = re.search(r"\{[\s\S]*\}", raw)
        if m:
            try:
                mode = json.loads(m.group(0)).get("mode")
                if mode in {"A", "B", "C", "D", "E"}:
                    return mode
            except json.JSONDecodeError:
                pass
        # 离线降级：关键词规则
        if doc_text:
            return "A"
        if any(k in user_input for k in ["起诉状", "借条", "答辩状", "申请书", "生成文书"]):
            return "C"
        if any(k in user_input for k in ["体检", "合规", "风险自查"]):
            return "D"
        if any(k in user_input for k in ["欠薪", "借钱不还", "押金", "纠纷", "离婚", "赔偿", "维权", "拖欠"]):
            return "B"
        return "E"

    # ---------- 主入口 ----------
    def dispatch(self, user_input: str, mode: Optional[str] = None, doc_name: str = "",
                 doc_text: str = "", our_role: str = "甲方", subject_type: str = "personal",
                 doc_type: str = "起诉状", focus: str = "", stream_callback=None) -> FinalOutput:
        """【性能埋点】包裹一次完整请求链路：开始计时 → 执行原有调度逻辑 →
        结束计时并自动打印全链路耗时诊断 + 识别瓶颈 + 生成优化方案。
        【P0-3流式】stream_callback：可选流式增量回调 fn(delta_text)，仅模式A审查生成环节使用；
        不传时走原有一次性完整返回逻辑（兜底兼容，行为不变）。
        埋点为纯增量：诊断结果挂到 FinalOutput.perf（可选字段），业务逻辑与返回内容不变。"""
        from multi_agents import performance as perf_mod
        perf_mod.start_profiler(f"router_dispatch·模式{mode or '自动识别'}")
        out = None
        try:
            out = self._dispatch(user_input, mode, doc_name, doc_text,
                                 our_role, subject_type, doc_type, focus, stream_callback)
            return out
        finally:
            analysis = perf_mod.stop_profiler()
            if out is not None and analysis is not None:
                try:
                    out.perf = analysis  # 诊断随响应返回（FinalOutput.perf 可选字段）
                except Exception:
                    pass

    def _dispatch(self, user_input: str, mode: Optional[str] = None, doc_name: str = "",
                  doc_text: str = "", our_role: str = "甲方", subject_type: str = "personal",
                  doc_type: str = "起诉状", focus: str = "", stream_callback=None) -> FinalOutput:
        # 规则5：输入安全过滤
        if is_unsafe_input(user_input + doc_text):
            g = GuardCheckResult(passed=True, message="输入安全过滤拦截（不进入Guard流程）")
            return FinalOutput(business_mode="BLOCKED",
                               data={"reply": UNSAFE_REPLY}, guard=g, disclaimer=config.DISCLAIMER)

        mode = self.detect_mode(user_input, doc_text, mode)

        # 模式A（合同审查）专项流水线：RAG本地知识库 + DeepSeek外接API驱动。
        # 【防幻觉】上下文=完整合同全文+过滤后RAG法条集合；Guard不通过直接拦截返回提示，
        # 不重试、不降级、不渲染报告（与其他模式的驳回重试链路区分）。
        if mode == "A":
            return self._dispatch_contract_review(user_input, doc_name, doc_text, our_role,
                                                  focus=focus, stream_callback=stream_callback)

        # Guard驳回 → 强制重检索重生成（GUARD_MAX_RETRIES 次）
        from multi_agents import performance as perf_mod
        for attempt in range(config.GUARD_MAX_RETRIES + 1):
            with perf_mod.step("RAG统一检索（模式B~E）", "rag"):
                evidence_pool = self._unified_retrieve(user_input, mode, doc_text)
            data, bm = self._run_pipeline(mode, user_input, doc_name, doc_text,
                                          our_role, subject_type, doc_type, evidence_pool)
            # 【根因3修复】必须传 dict：Guard 的 iter_evidences 只递归 dict/list，
            # 传 Pydantic 对象会静默产出0个证据，导致程序通道从未真正执行过。
            # 校验池 = 统一检索池 ∪ 结论实际携带的证据（Agent 针对各风险点定向RAG检索的
            # 法条同样是检索产物而非编造，若不并入会被 Guard 误判"编号不在证据池"）。
            from multi_agents.guard_check_agent import iter_evidences
            guard_pool = list(evidence_pool)
            seen = {(e.law_name, e.article_no) for e in guard_pool}
            raw = data.model_dump() if hasattr(data, "model_dump") else data
            for _, ev in iter_evidences(raw):
                key = (ev.get("law_name", ""), ev.get("article_no", ""))
                if key not in seen:
                    seen.add(key)
                    guard_pool.append(ev)
            with perf_mod.step("Guard程序通道校验（编号池比对/原文重叠/证据覆盖）", "guard"):
                guard_result = self.guard.check(raw, guard_pool)
            if guard_result.passed:
                break
            guard_result.retried_count = attempt + 1
            # 驳回：扩大检索（追加检索词）后重来
            user_input = user_input + " 相关法条 法律依据 民法典 劳动合同法"
        else:
            # 重试后仍未通过：只输出无结论的安全答复
            data, bm = {"reply": "经多次校验，本次输出仍无法条证据支撑确定性结论。" + NO_EVIDENCE_NOTICE,
                        "guard_rejected": [r.model_dump() for r in guard_result.rejected_items]}, mode
            guard_result.message = "已达最大重试次数，输出降级为无结论安全答复"
        return FinalOutput(business_mode=bm, data=data.model_dump() if hasattr(data, "model_dump") else data,
                           guard=guard_result, disclaimer=config.DISCLAIMER)

    # ---------- 模式A专项：合同审查流水线（步骤顺序见 contract_review.py） ----------
    def _dispatch_contract_review(self, user_input: str, doc_name: str, doc_text: str,
                                  our_role: str, focus: str = "", stream_callback=None) -> FinalOutput:
        from multi_agents.contract_review import ContractReviewPipeline, ReviewBlockedError
        from multi_agents.guard_check_agent import coverage_warning
        from multi_agents.post_guard import PostGuardAgent

        if is_unsafe_input(user_input + doc_text):
            g = GuardCheckResult(passed=True, message="输入安全过滤拦截（不进入Guard流程）")
            return FinalOutput(business_mode="BLOCKED",
                               data={"reply": UNSAFE_REPLY}, guard=g, disclaimer=config.DISCLAIMER)

        from multi_agents import performance as perf_mod
        pipeline = ContractReviewPipeline(self.rag)

        # ---- 上传文本预处理：清理空行/空格/乱码/特殊符号，仅用于内部检索与分析 ----
        from document_parse.parser import sanitize_contract_text
        from multi_agents.contract_review import restore_original_spans
        original_text = doc_text or user_input
        with perf_mod.step("文本预处理（清理空行/空格/乱码/特殊符号）", "pre",
                           {"chars": len(original_text)}):
            clean_text, clean_map = sanitize_contract_text(original_text)

        # ---- 业务缓存：相同合同+同一视角直接返回缓存报告，不重复调用LLM ----
        from multi_agents import review_cache as rcache
        cache_k = rcache.cache_key(f'{our_role}|{focus.strip()}', clean_text)
        with perf_mod.step("审查结果缓存查询", "other", {"cache_key": cache_k[:8]}):
            cached = rcache.load(cache_k)
        if cached:
            g = GuardCheckResult(**cached["guard"])
            g.message = "（缓存命中，本次未调用大模型）" + (g.message or "")
            return FinalOutput(business_mode="A", data=cached["data"],
                               guard=g, disclaimer=config.DISCLAIMER)

        try:
            # ---- 全链路业务异常兜底：任何未预期异常都转为用户可读提示，绝不透出后端堆栈 ----
            try:
                ctype, laws = pipeline.retrieve_law_set(clean_text)
            except ReviewBlockedError:
                raise
            except Exception as e:
                from multi_agents.contract_review import _error_log
                import traceback
                _error_log("未知异常·检索阶段", traceback.format_exc(limit=5))
                g = GuardCheckResult(passed=False, message="系统处理异常，请稍后重试；多次失败请联系管理员")
                return FinalOutput(business_mode="A",
                                   data={"review_error": "系统处理异常，请稍后重试；多次失败请联系管理员"},
                                   guard=g, disclaimer=config.DISCLAIMER)
        except ReviewBlockedError as e:
            g = GuardCheckResult(passed=False, message=str(e))
            return FinalOutput(business_mode="A",
                               data={"review_error": str(e)}, guard=g, disclaimer=config.DISCLAIMER)
        # 【2026-09-12 修复】RAG检索不到法条不再终止审查：继续执行完整链路，
        # 报告输出"部分法条未检索到，部分风险仅供参考"提示（原终止逻辑删除）
        if not laws:
            from multi_agents.contract_review import _debug_log
            _debug_log(f"[⚠️空法条池] 本次RAG未检索到任何法条：{config.PARTIAL_LAW_NOTICE}（不终止，继续审查）")

        # ---- 后置Guard（独立程序化兜底，不交给大模型自查）：最多重试2次防无限消耗API ----
        post_guard = PostGuardAgent()
        report, raw = None, ""
        post_result = None
        retry_note = ""
        soft_warnings = []  # 降级放行时的提示（随guard.warnings返回前端展示）
        try:
            for attempt in range(config.POST_GUARD_MAX_RETRIES + 1):  # 首次 + 最多2次重试
                try:
                    report, raw = pipeline.review(doc_name or "合同文书", clean_text,
                                                  our_role, retry_note=retry_note, focus=focus,
                                                  stream_callback=stream_callback)
                except ReviewBlockedError:
                    raise
                except Exception:
                    from multi_agents.contract_review import _error_log
                    import traceback
                    _error_log("未知异常·审查阶段", traceback.format_exc(limit=5))
                    raise ReviewBlockedError("系统处理异常，请稍后重试；多次失败请联系管理员")
                # 位置先在清理文本上定位（片段此时为干净摘抄，条款标题可匹配），偏移经索引映射换算为用户原文偏移；
                # 再把片段回填为用户原文（保留原文空格/字符，展示不改动用户原始合同）
                with perf_mod.step("数据格式化·原文位置定位与片段回填", "fmt"):
                    pipeline._locate_positions(report, clean_text, index_map=clean_map)
                    restore_original_spans(report, original_text, clean_text, clean_map)
                with perf_mod.step(f"后置Guard校验（整体·第{attempt + 1}次）", "guard",
                                   {"pool_empty": not laws}):
                    post_result = post_guard.check(raw, report.model_dump(), laws, attempt=attempt + 1,
                                                   contract_text=clean_text,
                                                   rag_pool_empty=not laws)
                if post_result.passed:
                    # 【2026-09-12 修复】空池场景：即使模型漏写诚实声明，也统一补齐，
                    # 确保后续Guard覆盖性校验放行（不终止审查）
                    if not laws:
                        from multi_agents.post_guard import sanitize_unverified_clauses
                        sanitize_unverified_clauses(report)
                    break
                # 【2026-09-12 修复】最终尝试仍仅存在"引用超出检索证据池"类软性问题
                # （无篡改、无逻辑冲突）：降级放行——标注缺少法条支撑仅供参考，不终止审查；
                # 真幻觉（篡改RAG原文）与逻辑冲突仍硬拦截（原有能力保留）
                if attempt >= config.POST_GUARD_MAX_RETRIES and post_result.only_soft:
                    from multi_agents.post_guard import sanitize_unverified_clauses
                    sanitize_unverified_clauses(report)
                    soft_warnings.append(
                        "⚠️ 后置Guard检测到部分法条引用未能在本次RAG检索结果中核验"
                        f"（{len(post_result.rejected)}处：{'、'.join(str(r.content) for r in post_result.rejected[:6])}"
                        f"{'…' if len(post_result.rejected) > 6 else ''}），"
                        "涉及风险条目已标注仅供参考，不构成确定性法律判断")
                    from multi_agents.contract_review import _debug_log
                    _debug_log("[后置Guard降级放行] 仅软性引用问题，已标注仅供参考，不终止审查")
                    post_result.passed = True
                    post_result.notice = ""
                    break
                # 明确列出被驳回的条号，让模型换用集合内法条或如实声明缺少依据
                bad_nos = sorted({r.content for r in post_result.rejected
                                  if r.layer == 1 and r.content.startswith("第") and r.content.endswith("条")})
                retry_note = ("上一次输出未通过独立后置校验（" +
                              "；".join(r.reason[:40] for r in post_result.rejected[:3]) + "）。"
                              + (f"以下条号不在本次RAG检索结果中，严禁再引用：{'、'.join(bad_nos)}。" if bad_nos else "")
                              + "你只能引用本次上下文给出的RAG法条原文，严禁引用任何其它法条或编号，"
                              "风险解读不得与所引法条矛盾；确无对应法条时写【缺少相关法条支撑，无法判定该条风险】，"
                              "请重新完整输出审查报告。")
        except ReviewBlockedError as e:
            # 校验不通过/超限/服务异常等：直接返回友好业务提示，不渲染报告
            g = GuardCheckResult(passed=False, message=str(e))
            return FinalOutput(business_mode="A", data={"review_error": str(e)},
                               guard=g, disclaimer=config.DISCLAIMER)
        if not post_result.passed or report is None:
            # 重试耗尽：直接返回错误提示，不渲染报告
            msg = post_result.notice if post_result else "本次审查未通过后置校验，请调整输入内容后重试"
            g = GuardCheckResult(passed=False, message=msg)
            return FinalOutput(business_mode="A", data={"review_error": msg},
                               guard=g, disclaimer=config.DISCLAIMER)

        # ---- 原有Guard程序通道保持不变（编号池比对/原文重叠/证据覆盖）；
        #      模式A不做LLM自查复核（确定性后置Guard已是最终兜底，符合"兜底校验不能交给大模型自查"） ----
        raw_dict = report.model_dump()
        guard_pool = list({(e.law_name, e.article_no): e for e in
                           [ev for c in report.clauses for ev in c.evidences]}.values())
        with perf_mod.step("Guard程序通道校验（编号池比对/原文重叠/证据覆盖）", "guard"):
            guard_result = self.guard.check(raw_dict, guard_pool, use_llm=False)
        if not guard_result.passed:
            # 校验不通过：直接返回提示，不渲染报告到前端
            msg = ("知识库检索不到对应法条，本次无法完成风险判定，请扩充知识库内容。"
                   "（Guard拦截：" + "；".join(r.reason[:50] for r in guard_result.rejected_items[:3]) + "）")
            g = GuardCheckResult(passed=False, rejected_items=guard_result.rejected_items, message=msg)
            return FinalOutput(business_mode="A", data={"review_error": msg},
                               guard=g, disclaimer=config.DISCLAIMER)

        # 降级放行的软性提示（超出检索证据池的引用已标注仅供参考）随guard结果返回前端
        for w in soft_warnings:
            guard_result.warnings.append(w)
        # 风险覆盖度警告：合同较长但仅识别出1条风险 → 提示可能未完整遍历
        contract_len = len(doc_text or user_input)
        warn = coverage_warning(len(report.clauses), contract_len)
        if warn:
            guard_result.warnings.append(warn)
        # 有效法条过少：前端展示"知识库未找到相关法条，部分内容无法做风险判断"
        if report.risk_summary.no_evidence_notice:
            guard_result.warnings.append(report.risk_summary.no_evidence_notice)
        # 全部校验通过 → 写入缓存（下次相同合同直接返回）
        rcache.save(cache_k, raw_dict, guard_result.model_dump())
        return FinalOutput(business_mode="A", data=raw_dict, guard=guard_result,
                           disclaimer=config.DISCLAIMER)

    # ---------- 统一RAG检索（一套知识库复用；模式B~E使用） ----------
    # 注：模式A合同审查已迁移至 contract_review.py 专项流水线（多query检索+噪声过滤+补充重试），
    # 此处保留其余业务模式的统一检索。
    def _unified_retrieve(self, user_input: str, mode: str, doc_text: str):
        query = user_input
        res = self.rag.search(query)
        return res.evidences

    # ---------- 分发专业Agent ----------
    def _run_pipeline(self, mode: str, user_input: str, doc_name, doc_text,
                      our_role, subject_type, doc_type, evidence_pool):
        criminal_note = ""
        if mode == "B":
            criminal_res = self.criminal.check(doc_text or user_input, evidence_pool)
            criminal_note = self.criminal.summarize_note(criminal_res)

        if mode == "B":
            domain = self._pick_domain(user_input)
            agent = self.labor if domain == "labor" else self.civil
            report = agent.consult_case(user_input, evidence_pool)
            report.criminal_risk_note = criminal_note
            report.precedent_hint = "判例检索：可通过预留接口 import_precedents() 导入公开裁判文书后启用类案参考。"
            return report, "B"

        if mode == "C":
            return self._generate_draft(user_input, doc_type, evidence_pool), "C"

        if mode == "D":
            return self.admin.check(user_input, subject_type, evidence_pool), "D"

        # 模式E：法条通俗科普
        return self._qa(user_input, evidence_pool), "E"

    def _pick_domain(self, text: str) -> str:
        labor_kw = ["劳动", "工资", "欠薪", "辞退", "工伤", "社保", "竞业", "试用期", "加班", "劳动合同", "劳务"]
        return "labor" if any(k in text for k in labor_kw) else "civil"

    # ---------- 模式C：文书初稿 ----------
    def _generate_draft(self, user_input: str, doc_type: str, evidence_pool):
        from multi_agents.schemas import DocumentDraft, DraftClauseNote
        from multi_agents.base_agent import build_evidence_context
        from multi_agents import performance as perf_mod
        system = ("你是法律文书起草助手，为普通人生成符合司法格式的常用文书初稿。"
                  "只允许引用给出的【证据】法条；无法条支撑的条款注明需要律师确认。"
                  '严格输出JSON：{"doc_type","title","body","clause_notes":[{"clause_text","note",'
                  '"evidences":[{law_name,article_no,chapter,text,score,search_type}]}],"fill_hints":[]}。')
        ctx = build_evidence_context(evidence_pool)
        with perf_mod.llm_purpose("大模型·文书起草"):
            raw = self.llm.chat_safe(system, f"文书类型：{doc_type}\n法条证据：\n{ctx}\n\n案件事实要素：{user_input}")
        import re, json
        m = re.search(r"\{[\s\S]*\}", raw)
        data = {}
        if m:
            try:
                data = json.loads(m.group(0))
            except json.JSONDecodeError:
                data = {}
        if not data.get("body"):
            data = {"doc_type": doc_type, "title": doc_type,
                    "body": f"【离线演示模式】{doc_type}初稿占位。\n\n（需配置LLM后生成正式初稿）\n\n" +
                            NO_EVIDENCE_NOTICE,
                    "clause_notes": [], "fill_hints": ["请补充当事人信息、事实经过、诉求等要素"]}
        data.setdefault("clause_notes", [])
        data.setdefault("fill_hints", [])
        return DocumentDraft.model_validate(data)

    # ---------- 模式E：科普问答 ----------
    def _qa(self, question: str, evidence_pool):
        from multi_agents.schemas import QAResponse
        from multi_agents.base_agent import build_evidence_context
        from multi_agents import performance as perf_mod
        system = ("你是法律科普助手，用大白话回答普通人关于法律名词、生活场景的问题。"
                  "只允许基于给出的【证据】法条解释；没有对应证据时明确说“未检索到相关法条依据”。"
                  '严格输出JSON：{"question","plain_answer","risk_tips":[],"practical_tips":[],'
                  '"evidences":[{law_name,article_no,chapter,text,score,search_type}]}。')
        ctx = build_evidence_context(evidence_pool)
        with perf_mod.llm_purpose("大模型·科普问答"):
            raw = self.llm.chat_safe(system, f"法条证据：\n{ctx}\n\n问题：{question}")
        import re, json
        m = re.search(r"\{[\s\S]*\}", raw)
        data = {}
        if m:
            try:
                data = json.loads(m.group(0))
            except json.JSONDecodeError:
                data = {}
        if not data.get("plain_answer"):
            data = {"question": question, "plain_answer": NO_EVIDENCE_NOTICE + "（离线模式）",
                    "risk_tips": [], "practical_tips": ["配置LLM API后可获得完整解答"],
                    "evidences": [e.model_dump() for e in evidence_pool]}
        return QAResponse.model_validate(data)
