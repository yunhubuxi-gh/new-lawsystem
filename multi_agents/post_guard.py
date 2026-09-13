# -*- coding: utf-8 -*-
"""
独立后置 Guard-Agent 校验组件（业务兜底，纯程序化判定，不交给大模型自查）
================================================================
⛔ 永久安全禁令（全项目强制生效）：禁止任何爬虫/联网抓取政府官网法条；
   全部法律素材只能来源于本地向量知识库。

定位：合同审查流水线的最后一道关卡（后置拦截），在 DeepSeek 输出之后独立运行：
  第一层【幻觉校验】：模型输出中【检索得到法律依据】段引用的每一个法条编号，
        必须来自本次RAG返回的片段；
  第二层【逻辑冲突校验】：引用法条与风险解读明显冲突（如定级高风险却写"合法有效"）
        → 判定校验失败。

【2026-09-12 修复：区分"真幻觉"与"用户合同内容"，避免霸王条款类合同被误拦】
1. 幻觉扫描范围收窄：只扫描模型输出的【检索得到法律依据】段（法律依据是法条引用的
   唯一合法位置）。合同原文片段/修改建议中出现的"第X条"属于合同自身条款或改写内容，
   不再作为法条引用校验对象——用户输入的合同原文（哪怕是模拟违法/霸王条款）永远不会
   被判为幻觉；保留原 contract_nos 排除作为双保险；
2. 驳回分级：
   - severity="unverified"（软）：引用的条号不在本次RAG池（知识库未收录该法律时，
     模型引用真实法条也无法核验，属于"超出检索证据池"而非凭空篡改）→ 最终尝试时
     降级处理：标注仅供参考放行，不终止审查（Router调用 sanitize_unverified_clauses）；
   - severity="fabricate"（硬）：证据原文与RAG检索原文不一致（疑似篡改）→ 真幻觉，
     拦截终止（原能力保留）；
   - severity="conflict"（硬）：风险等级与解读逻辑冲突 → 拦截终止（原能力保留）。
3. RAG完全未检索到法条（rag_pool_empty=True）：第1a/1b层跳过，不终止审查，
   由调用方输出"部分法条未检索到，部分风险仅供参考"提示继续出报告；第2层照常校验。

设计约束：
  - 纯规则/程序判定，绝不调用 LLM 让模型自查自己的输出；
  - 校验日志直接打印 + 追加到 data/guard_check.log（简单文本，不做复杂持久化）；
  - 重试策略由 Router 控制：最多重试2次，避免无限循环消耗API额度。
"""
import re
from datetime import datetime
from typing import List, Optional

import config
from legal_rag.schemas import RetrievedEvidence

# 前端拦截提示（第一层幻觉·硬性，固定文案）
HALLUCINATION_NOTICE = "检测到内容生成幻觉，本次审查无法完成，请调整输入内容"
GENERIC_FAIL_NOTICE = "本次审查未通过后置校验，无法输出报告，请调整输入内容后重试"

_ART_RE = re.compile(r"第[零一二三四五六七八九十百千0-9〇]+条")
# 【2026-09-12 修复】法律依据段提取：幻觉校验只针对模型报告中的"法律依据"部分，
# 合同原文片段/修改建议等合同侧内容不参与法条引用校验
_LEGAL_BASIS_RE = re.compile(r"【检索得到[^】]*依据】[:：]?([\s\S]*?)(?=【风险解读】|【合同修改建议】|$)")
# 【P0-4】JSON Mode输出的法律依据字段提取（模型按JSON Schema输出时使用）
_JSON_BASIS_RE = re.compile(r'"(?:legal_text|legal_article|legal_basis|legal_law)"\s*:\s*"((?:[^"\\]|\\.)*)"')


def _basis_scan_text(raw_output: str) -> str:
    """提取"法律依据"扫描文本：文本模板优先取【检索得到法律依据】段；
    JSON输出取 legal_* 字段值；两者皆无则回退全文（保证检测能力不丢失）"""
    segments = _LEGAL_BASIS_RE.findall(raw_output or "")
    if segments:
        return "\n".join(segments)
    fields = _JSON_BASIS_RE.findall(raw_output or "")
    if fields:
        return "\n".join(fields)
    return raw_output or ""

# 第二层：简单逻辑冲突规则（风险等级 vs 解读表述）。
# 有意保持简单确定：只拦"明显自相矛盾"，不做语义级判断（那是LLM业务链路的事）。
_CONFLICT_RULES = [
    # (高风险/中风险 不应出现的表述)
    (("高风险", "中风险"), ["合法有效", "不违反法律", "并不违法", "不构成违约", "无法律风险", "没有任何问题"]),
    # 低风险 不应出现的表述
    (("低风险",), ["直接无效", "构成犯罪", "严重违法", "当然无效"]),
]


def _guard_log(msg: str) -> None:
    """关键校验日志：打印 + 追加单文件（不做复杂持久化）"""
    line = f"{msg}"
    try:
        print(line)
    except Exception:
        pass
    try:
        from log_utils import append_line
        append_line(config.BASE_DIR / "data" / "guard_check.log", line)
    except Exception:
        pass


def _norm(s: str) -> str:
    return re.sub(r"[\s，。、；：“”‘’（）()\[\]【】《》.,;:\"']", "", s or "")


def _overlap(a: str, b: str) -> float:
    """字符4-gram包含率：a 的片段有多少出现在 b 中（法条原文回贴校验用）"""
    a, b = _norm(a), _norm(b)
    if not a:
        return 0.0
    grams = {a[i:i + 4] for i in range(0, max(len(a) - 3, 0))} if len(a) > 3 else {a}
    return sum(1 for g in grams if g in b) / len(grams)


class PostGuardRejected:
    # severity: "fabricate"=真幻觉（篡改RAG原文，硬拦截）/ "conflict"=逻辑冲突（硬拦截）
    #           "unverified"=引用超出本次检索证据池（软，最终尝试降级放行）
    def __init__(self, layer: int, location: str, content: str, reason: str,
                 severity: str = "unverified"):
        self.layer, self.location, self.content, self.reason = layer, location, content, reason
        self.severity = severity


class PostGuardResult:
    def __init__(self, passed: bool, rejected: List[PostGuardRejected], attempt: int):
        self.passed, self.rejected, self.attempt = passed, rejected, attempt
        self.notice = ""
        self.warnings: List[str] = []  # 降级放行时的提示（随guard结果返回前端展示）
        if not passed:
            self.notice = HALLUCINATION_NOTICE if any(r.layer == 1 for r in rejected) else GENERIC_FAIL_NOTICE

    @property
    def only_soft(self) -> bool:
        """是否仅存在"引用超出检索证据池"类软性问题（无真幻觉/逻辑冲突）——可降级放行"""
        return bool(self.rejected) and all(r.severity == "unverified" for r in self.rejected)


# 新System Prompt规定的"法条不足诚实声明"：出现该表述的条款是如实告知而非幻觉，不拦截
NO_LAW_DECLARATION = "缺少相关法条支撑"


class PostGuardAgent:
    """独立后置校验：check(模型原始输出, 结构化报告, 本次RAG法条集合)。全程程序判定。
    contract_text 用于排除合同自身条款号的误判（合同条款"第26条"不是法条引用）。"""

    name = "后置Guard校验组件"

    @staticmethod
    def _contract_article_nos(contract_text: str) -> set:
        """合同原文里出现过的全部条款编号（归一化为中文"第X条"形式）"""
        from legal_rag.chunking import normalize_article_no
        nos = set()
        for no in _ART_RE.findall(contract_text or ""):
            n = normalize_article_no(no)
            if n:
                nos.add(n)
        return nos

    def check(self, raw_output: str, report_dict: dict,
              rag_laws: List[RetrievedEvidence], attempt: int = 1,
              contract_text: str = "", rag_pool_empty: bool = False) -> PostGuardResult:
        """后置校验：check(模型原始输出, 结构化报告, 本次RAG法条集合)。全程程序判定。
        contract_text 仅用于【排除】合同自身条款号的误判（合同条款"第26条"不是法条引用），
        绝不作为幻觉判定依据——幻觉校验只针对模型输出的审查报告（法律依据部分）。
        rag_pool_empty=True：本次RAG完全未检索到法条，跳过第1层（不终止审查，
        由调用方输出"部分法条未检索到"提示），第2层逻辑冲突照常校验。"""
        rejected: List[PostGuardRejected] = []
        pool_nos = {e.article_no for e in rag_laws}
        pool_no_text = {}
        for e in rag_laws:
            pool_no_text.setdefault(e.article_no, e.text)
        contract_nos = self._contract_article_nos(contract_text)

        # ---------- 第一层：幻觉校验（rag_pool_empty 时跳过，不终止审查） ----------
        if not rag_pool_empty:
            # 1a. 法条引用编号必须存在于本次RAG召回集合。
            #     【扫描范围=模型报告的【检索得到法律依据】段】——合同原文片段/修改建议中的
            #     "第X条"是合同自身条款或合同侧改写内容，不是法条引用，不参与校验；
            #     合同原文中出现过的条款号仍双重排除，防误拦。
            #     引用超出检索证据池 → severity="unverified"（软，最终尝试降级放行），
            #     不再因知识库未收录某部法律而终止整份审查。
            from legal_rag.chunking import normalize_article_no
            scan_text = _basis_scan_text(raw_output)
            cited = {normalize_article_no(no) for no in _ART_RE.findall(scan_text)}
            cited.discard("")
            for no in sorted(cited):
                if no in contract_nos:
                    continue
                if no not in pool_nos:
                    rejected.append(PostGuardRejected(
                        1, "legal_basis", no,
                        f"引用法条编号{no}不在本次RAG返回片段中（超出检索证据池，无法核验）",
                        severity="unverified"))

            # 1b. 结构化报告里每条风险的 evidences 必须：编号在池内 + 原文与RAG原文一致（防回贴篡改）
            clauses = report_dict.get("clauses", []) if isinstance(report_dict, dict) else []
            for i, c in enumerate(clauses or []):
                if not isinstance(c, dict):
                    continue
                evs = c.get("evidences") or []
                interp = c.get("risk_interpretation", "") or c.get("plain_explanation", "")
                if (c.get("risk_level") in ("高风险", "中风险", "低风险") and not evs):
                    if NO_LAW_DECLARATION in interp:
                        # 模型如实声明"缺少相关法条支撑，无法判定该条风险"——诚实输出，放行
                        continue
                    rejected.append(PostGuardRejected(
                        1, f"clauses[{i}]", str(c.get("quoted_span", ""))[:60],
                        "风险点未附带本次RAG法条，判定为缺少依据的幻觉输出",
                        severity="unverified"))
                    continue
                for ev in evs:
                    no = ev.get("article_no", "")
                    if no not in pool_nos:
                        rejected.append(PostGuardRejected(
                            1, f"clauses[{i}].evidences", f"{ev.get('law_name', '')}{no}",
                            f"引用法条{no}不在本次RAG返回片段中，判定为幻觉",
                            severity="unverified"))
                        continue
                    if _overlap(ev.get("text", ""), pool_no_text.get(no, "")) < 0.6:
                        rejected.append(PostGuardRejected(
                            1, f"clauses[{i}].evidences", no,
                            f"法条{no}原文与RAG检索原文不一致，疑似篡改",
                            severity="fabricate"))

        # ---------- 第二层：简单逻辑冲突校验（任何情况都校验） ----------
        clauses = report_dict.get("clauses", []) if isinstance(report_dict, dict) else []
        for i, c in enumerate(clauses or []):
            if not isinstance(c, dict):
                continue
            level = c.get("risk_level", "")
            interp = c.get("risk_interpretation", "") or c.get("plain_explanation", "")
            for levels, bad_words in _CONFLICT_RULES:
                if level in levels:
                    for w in bad_words:
                        if w in interp:
                            rejected.append(PostGuardRejected(
                                2, f"clauses[{i}]", w,
                                f"风险等级「{level}」与风险解读中「{w}」明显冲突",
                                severity="conflict"))
                            break

        passed = len(rejected) == 0
        _guard_log(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] [PostGuard] 第{attempt}次校验 "
                   f"{'✅通过' if passed else '❌拦截'}｜RAG法条{len(rag_laws)}条"
                   f"{'（空池降级模式）' if rag_pool_empty else ''}｜"
                   f"法律依据段引用条号{sorted(set(_ART_RE.findall(_basis_scan_text(raw_output))))}")
        for r in rejected:
            _guard_log(f"    [第{r.layer}层驳回·{r.severity}] {r.location}｜{r.reason}｜{r.content[:50]}")
        return PostGuardResult(passed, rejected, attempt)


def sanitize_unverified_clauses(report) -> int:
    """【降级放行配套】给无证据支撑的风险条目补诚实声明：
    - 使其满足Guard覆盖性校验的"如实声明"放行条件；
    - 前端识别该声明后展示"🈚 无法条支撑 · 仅供参考"徽标；
    只补声明，不改动模型的风险判断内容本身。返回补充声明的条数。
    report: ContractReviewReport（Pydantic模型）。"""
    n = 0
    for c in getattr(report, "clauses", []) or []:
        if getattr(c, "evidences", None):
            continue
        interp = c.risk_interpretation or c.plain_explanation or ""
        if NO_LAW_DECLARATION in interp:
            continue
        note = "（缺少相关法条支撑，无法判定该条风险，仅供参考）"
        c.risk_interpretation = (interp + note).strip()
        c.plain_explanation = c.risk_interpretation
        n += 1
    return n
