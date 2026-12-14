# -*- coding: utf-8 -*-
"""
合同审查专项流水线：RAG 本地知识库 + DeepSeek-V4-Flash 外接API驱动
================================================================
⛔ 永久安全禁令（全项目强制生效 · 不可绕过 · 不可忽略）：
1. ❌ 永久禁止编写、运行任何爬虫、网页抓取、HTTP批量请求、并发访问、爆破、
      自动翻页、IP代理抓取相关代码；
2. ❌ 永久禁止程序自动化访问、拉取国家法律法规数据库、政府、法院官网获取法条文本；
      全部法律素材只能来源于本地向量知识库；
3. ✅ 法律素材仅允许两个来源：① 本地已经导入知识库的文档；
      ② 公开GitHub下载的开源数据集（禁止运行数据集内部爬虫脚本）；
4. ❌ 全部业务模块，禁止程序主动联网抓取网页法条；本约束对bug修复、新增功能、
      知识库扩充全部强制生效。

【防幻觉核心逻辑】
发给 DeepSeek 的上下文只有两件东西：
  ① 完整待审合同全文（禁止截取片段，强制逐段扫描整篇）；
  ② RAG 从本地知识库检索并过滤后的法条原文集合。
不提供任何其他外部法律资料，大模型不允许使用自身训练记忆。
本模块【已彻底移除离线规则引擎】：无 LLM Key 或检索无法条时直接明确拒绝，绝不输出占位报告。
"""
import json
import re
from collections import OrderedDict
from datetime import datetime
from typing import List, Optional, Tuple

import config
from legal_rag.retriever import LegalRAG
from legal_rag.schemas import RetrievedEvidence
from llm_client import get_llm
from multi_agents.schemas import ContractReviewReport, ClauseRisk, FairnessScore, RiskSummary
from multi_agents.post_guard import GENERIC_FAIL_NOTICE


# 解析失败重试的固定格式纠正提示（原在多处逐字重复，收敛为常量）
FORMAT_RETRY_NOTE = ("上一次输出未解析出任何风险条目，通常是JSON格式不符。"
                     "请严格按系统指令规定的格式重新输出：只输出一个JSON对象"
                     '{"grade":"A|B|C|D","risks":[{"quote":"...","level":"高|中|低",'
                     '"legal_law":"...","legal_article":"...","legal_text":"...",'
                     '"interpretation":"...","suggestion":"..."}]}，'
                     "不要输出JSON以外的任何文字。")


def _norm_span(s: str) -> str:
    """原文片段归一化：去空白与标点，供去重相似度计算"""
    return re.sub(r"[\s，。、；：“”‘’（）()\[\]【】《》.,;:\"'—\-]", "", s or "")

# ================= 固化 System Prompt（业务实用版，全项目合同审查统一使用） =================
# 【2026-09-12 改造记录】
# - v1：旧版长 Prompt（含教程式说明）替换为业务版核心规则（用户逐字给定）；
# - v2："规定的输出格式"在核心规则后统一定义（评级/统计/五段式模板），保证可程序解析；
# - v3（本次）：追加"输出纪律"块，解决业务套话/空话问题——
#   ①禁止"请注意咨询专业律师"等重复套话，免责声明由系统固定放报告最底部、只出现一次，
#     模型不需要输出任何免责声明；②拒绝法律历史/立法背景/概念教学等空泛科普；
#   ③全部分析紧扣当前合同条款，仅输出与该合同直接相关的风险、法条、修改建议；
#   配套解析层兜底：_strip_boilerplate 剥除条目末尾漏出的套话句（剥后无实质内容则保留原样）；
#   原有调用参数保持不变（temperature=0.1/top_p=0.3/max_tokens=8192/thinking=disabled）。
SYSTEM_REVIEW_PROMPT = """你是合同风险审查助手。硬性规则：仅允许使用本次上下文RAG检索给到的法条内容，禁止使用你内置记忆里的法律知识。
如果提供的法条不足以判断条款风险，严禁编造法条、法律规定。
每一条风险分析，必须附上检索给到的法条原文作为依据。
输出严格为规定的JSON格式，不要多余抒情、不要多余的科普大段文字，聚焦合同风险本身，给出可落地的修改建议。

# 输出格式（严格执行：只输出一个JSON对象，不要输出JSON以外的任何文字，不要用markdown代码块包裹）
{"grade":"A或B或C或D","risks":[
 {"quote":"合同原文片段，逐字摘抄合同中有问题的原始原文",
  "level":"高或中或低",
  "legal_law":"法条所属法律全名，如：中华人民共和国民法典",
  "legal_article":"法条编号，如：第五百八十五条",
  "legal_text":"RAG提供的法条原文，逐字摘抄",
  "interpretation":"风险解读，简洁直白不超过80字，普通人看得懂，只说这条有什么问题、对我方有什么后果",
  "suggestion":"合同修改建议，直接给出修改后的条款文本，可复制粘贴替换原文片段，不要写空话"}]}
任务要求：逐段完整遍历给到的合同文本，把全部潜在风险全部找出来，不许找到一处风险就结束任务。
风险等级三档严格区分（level取值）：
"高"=【高风险-条款无效】：违反法律强制性规定，该约定在法律层面直接无效。典型：无条件不退押金、完全免除出租方法定维修义务、不可抗力全部损失转嫁给一方、不合理免除人身损害责任。
"中"=【中风险-显失公平/可调整】：约定明显偏袒单方，权利义务不对等，可以请求人民法院予以调整；例如违约金比例显著高于实际损失。
"低"=【低风险-约定模糊，潜在纠纷隐患】：文字表述不清，后续容易产生争议。
公平性总评级：A/B/C/D。D代表大量无效霸王条款，极高风险；C存在多处不公平约定；B少量瑕疵；A整体较为公平。
若某条风险确无可引用的RAG法条：legal_law、legal_article、legal_text 均填空字符串""，
且 interpretation 必须以"缺少相关法条支撑，无法判定该条风险"开头，严禁编造。
没有风险时 risks 输出空数组[]。

# 输出纪律（防套话/防空话，严格执行）
1. 禁止输出"请注意咨询专业律师""本报告仅供参考"这类重复套话；不要在任何一条风险里重复免责声明。
   免责声明由系统统一固定放在报告最底部，只出现一次，你不需要输出任何免责声明。
2. 拒绝空泛的理论科普：不要输出法律历史、立法背景、法学概念定义教学等大段无关内容。
3. 全部分析必须紧扣当前合同的具体条款原文，仅输出和这份合同直接相关的风险、对应法条、修改建议，
   不要扩展到合同以外的场景。
4. 只输出JSON本身，interpretation/suggestion 等字段值内部不得包含未转义的双引号。"""

# ================= 合同类型识别与多组扩展检索Query =================
# 每类：类型关键词 → 识别用关键词 / 多组检索query / 噪声剔除词（业务不匹配法条）/ 主责Agent域
CONTRACT_TYPE_PROFILES = {
    "房屋租赁": {
        "detect": ["租赁", "租房", "出租", "承租", "房东", "租客", "押金", "租金"],
        "queries": [
            "民法典 租赁合同",
            "民法典 押金返还",
            "民法典 格式条款无效",
            "民法典 违约金过高",
            "民法典 租赁期满续租",
            "民法典 租赁维修义务",
            "民法典 免责条款无效",
            "民法典 民事诉讼管辖",
        ],
        "exclude": ["融资租赁"],  # 住房租赁过滤融资租赁相关条文
        "supplement": ["民法典 不可抗力", "民法典 合同解除 转租", "民事诉讼法 协议管辖"],
        "domain": "civil_agent",
    },
    "劳务用工": {
        "detect": ["劳务", "用工", "雇佣", "工伤", "工资", "加班"],
        "queries": ["民法典 劳务合同 工伤", "劳动合同法 工资 加班", "民法典 免责条款无效 人身损害",
                    "劳动合同法 违约金 劳动者", "民法典 劳务 损害赔偿责任"],
        "exclude": ["融资租赁"],
        "supplement": ["劳动合同法 社会保险", "民法典 侵权责任 赔偿"],
        "domain": "labor_agent",
    },
    "买卖合同": {
        "detect": ["买卖", "购销", "标的物", "交付", "验收", "质量标准"],
        "queries": ["民法典 买卖合同 标的物", "民法典 质量不符合约定", "民法典 格式条款无效",
                    "民法典 违约金过高 赔偿", "民法典 所有权转移 风险负担", "民法典 定金 违约金"],
        "exclude": ["融资租赁"],
        "supplement": ["民法典 合同解除 退货", "民事诉讼法 协议管辖"],
        "domain": "civil_agent",
    },
    "民间借贷": {
        "detect": ["借款", "借条", "利息", "本金", "还款", "担保", "砍头息"],
        "queries": ["民法典 借款合同 利息", "民法典 禁止高利放贷", "民法典 担保 保证",
                    "民法典 违约金过高", "民法典 自然人之间借款"],
        "exclude": [],
        "supplement": ["民法典 逾期利息", "民法典 流质条款"],
        "domain": "civil_agent",
    },
    "合作经营": {
        "detect": ["合作", "合伙", "分成", "入股", "利润分配", "对赌"],
        "queries": ["民法典 合伙合同", "民法典 违约金过高", "民法典 合同解除",
                    "民法典 格式条款无效", "民法典 保密义务"],
        "exclude": [],
        "supplement": ["民法典 合同变更 转让", "民事诉讼法 协议管辖"],
        "domain": "civil_agent",
    },
    "服务承揽": {
        "detect": ["服务", "委托", "承揽", "开发", "交付成果", "验收标准"],
        "queries": ["民法典 委托合同", "民法典 承揽合同 验收", "民法典 格式条款无效 免责",
                    "民法典 违约金过高", "民法典 知识产权 成果归属"],
        "exclude": [],
        "supplement": ["民法典 合同解除", "民法典 数据 个人信息 保密"],
        "domain": "civil_agent",
    },
    # 【新增】采购供货：采购/供货类合同的核心风险集中在付款条件，必须检索中小企业款项支付条例
    # （60日付款、禁"背靠背"、逾期日万分之五），否则该场景拿不到直接依据。
    "采购供货": {
        "detect": ["采购", "供应商", "供货", "招标", "中标", "验收合格后付款"],
        "queries": ["保障中小企业款项支付条例 付款期限 六十日",
                    "大型企业 收到第三方付款 后再支付 背靠背",
                    "逾期付款 利息 日万分之五",
                    "商业汇票 应收账款 变相延期支付",
                    "民法典 买卖合同 标的物 质量标准 验收",
                    "民法典 违约金过高 调整",
                    "民法典 所有权转移 风险负担"],
        "exclude": ["融资租赁"],
        "supplement": ["民法典 合同解除 退货", "民营经济促进法 拖欠中小企业账款",
                       "民法典 定金 违约金"],
        "domain": "civil_agent",
    },
    # 【新增】竞业限制：依据在劳动合同法第23、24条（期限不超二年、须付经济补偿），
    # 原实现会把此类合同误判为"劳务用工"或"合作经营"，检索组不聚焦竞业条款。
    "竞业限制": {
        "detect": ["竞业", "竞业限制", "竞业禁止", "竞争业务"],
        "queries": ["劳动合同法 竞业限制 人员范围 高级管理人员",
                    "劳动合同法 竞业限制 期限 不得超过二年",
                    "劳动合同法 竞业限制 经济补偿 按月支付",
                    "劳动合同法 违约金 竞业限制",
                    "反不正当竞争法 商业秘密",
                    "民法典 合同效力 强制性规定"],
        "exclude": ["工伤"],
        "supplement": ["民法典 违约金过高", "民法典 合同解除"],
        "domain": "labor_agent",
    },
    # 【新增】保密协议：依据在劳动合同法第23、90条与反不正当竞争法商业秘密条款。
    "保密协议": {
        "detect": ["保密", "商业秘密", "涉密", "保密义务"],
        "queries": ["劳动合同法 保密义务 保密协议",
                    "劳动合同法 劳动者 违反保密义务 赔偿",
                    "反不正当竞争法 商业秘密 侵犯",
                    "民法典 保密义务 附随义务",
                    "民法典 违约金过高",
                    "民法典 格式条款无效"],
        "exclude": ["国家秘密"],
        "supplement": ["民法典 合同解除", "民法典 损害赔偿范围"],
        "domain": "labor_agent",
    },
}

# 标题优先识别：合同开头通常有标题，比全文词频可靠。
# 原因：实测"劳务""工资""合作""服务"等词在多类合同中普遍出现，纯词频会把
# 采购合同误判为劳务用工、保密协议误判为合作经营。按本表顺序匹配，越具体的在前。
# 匹配失败（正文无标题）时自动回退原词频逻辑，行为与改造前一致。
TITLE_HINTS = [
    ("竞业限制", ["竞业限制", "竞业禁止", "竞业协议"]),
    ("保密协议", ["保密协议", "保密合同", "商业秘密保护协议"]),
    ("采购供货", ["采购合同", "采购协议", "供货合同", "供货协议", "采购"]),
    ("房屋租赁", ["租赁合同", "租房合同", "房屋租赁"]),
    ("民间借贷", ["借条", "借款合同", "借款协议"]),
    ("劳务用工", ["劳务协议", "劳务合同", "用工协议", "雇佣合同"]),
    ("服务承揽", ["服务合同", "承揽合同", "委托合同", "商务服务"]),
    ("合作经营", ["合作协议", "合伙协议", "合作合同"]),
    ("买卖合同", ["买卖合同", "购销合同"]),
]
# 兜底类型（识别不出时）：通用合同风险query组
GENERIC_PROFILE = {
    "detect": [], "domain": "civil_agent", "exclude": [],
    "queries": ["民法典 合同效力 强制性规定 无效", "民法典 格式条款无效", "民法典 违约金过高",
                "民法典 免责条款无效", "民法典 合同解除 违约责任", "民事诉讼法 合同纠纷 管辖"],
    "supplement": ["民法典 损害赔偿范围", "民法典 不可抗力"],
}

RISK_EMOJI_MAP = {"🔴": "高风险", "🟡": "中风险", "🟢": "低风险"}


def _law_meta_badge(e: "RetrievedEvidence") -> str:
    """【P1-1】法条元数据徽标：（2023修订，现行有效）。无修订信息时不输出，避免噪声。"""
    parts = []
    if getattr(e, "revision", ""):
        parts.append(f"{e.revision}")
    status = getattr(e, "status", "") or "现行有效"
    if status != "现行有效":
        parts.append(status)
    elif parts:
        parts.append("现行有效")
    return f"（{'，'.join(parts)}）" if parts else ""


def _debug_log(msg: str) -> None:
    """完整调试日志：query列表/原始chunk/过滤后法条集合，落盘（带轮换）+ 打印，便于排查召回异常"""
    try:
        from log_utils import append_line
        append_line(config.CONTRACT_DEBUG_LOG_PATH, msg)
    except Exception:
        pass
    try:
        print(msg)
    except Exception:
        pass


def _error_log(scene: str, detail: str) -> None:
    """业务异常日志：时间/场景/明细（含原始报错），落盘 data/business_errors.log 供线上排查"""
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] [{scene}] {detail}"
    try:
        print(line)
    except Exception:
        pass
    try:
        from log_utils import append_line
        append_line(config.BASE_DIR / "data" / "business_errors.log", line)
    except Exception:
        pass


class ContractReviewPipeline:
    """模式A专项流水线。步骤顺序严禁调换：
    1 识别合同类型 → 2 多组query批量检索 → 3 后过滤噪声 → 4 法条不足补充重试 →
    5 组装【完整合同全文+过滤后法条】→ 6 DeepSeek分析 → 7 Guard双重校验（Router侧执行）。"""

    def __init__(self, rag: LegalRAG):
        self.rag = rag
        self.llm = get_llm()
        # 【性能】分词缓存：法条chunk/合同全文在检索过滤、送审排序中被反复分词，
        # 同一文本只分词一次（有界，防跨请求无限增长）
        self._tok_cache: "OrderedDict[str, set]" = OrderedDict()

    # ---------- 步骤1：识别合同业务类型（关键词优先 → LLM辅助 → 通用兜底，绝不阻断主流程） ----------
    def detect_contract_type(self, contract_text: str) -> str:
        # ① 标题优先：合同开头标题比全文词频可靠（避免"劳务/工资/合作"等泛词误判）
        #    取开头中出现位置最靠前的类型词（标题通常在首句），平局时按 TITLE_HINTS 顺序。
        head = contract_text[:300]
        best_pos, best_name = None, None
        for name, hints in TITLE_HINTS:
            for h in hints:
                i = head.find(h)
                if i >= 0 and (best_pos is None or i < best_pos):
                    best_pos, best_name = i, name
        if best_name:
            _debug_log(f"[类型识别] 标题命中「{best_name}」(位置{best_pos})")
            return best_name
        # ② 回退：全文词频（原逻辑，保持不变）
        best, best_hits = "通用合同", 0
        for name, p in CONTRACT_TYPE_PROFILES.items():
            hits = sum(1 for k in p["detect"] if k in contract_text)
            if hits > best_hits:
                best, best_hits = name, hits
        if best_hits > 0:
            return best
        # 关键词零命中：LLM辅助识别（失败/离线/识别不出 → 自动降级"通用合同"，普通检索不阻断）
        llm_type = self._llm_detect_type(contract_text)
        if llm_type:
            _debug_log(f"[类型识别] 关键词零命中，LLM辅助识别为「{llm_type}」")
            return llm_type
        _debug_log("[类型识别] 关键词与LLM均未识别出类型，降级为「通用合同」普通检索")
        return best

    def _llm_detect_type(self, contract_text: str) -> str:
        """LLM辅助识别文档类型；任何失败返回空串（调用方降级），不抛异常不重试"""
        if self.llm.offline:
            return ""
        candidates = "、".join(list(CONTRACT_TYPE_PROFILES.keys()) + ["通用合同"])
        from multi_agents import performance as perf_mod
        try:
            with perf_mod.llm_purpose("大模型·合同类型识别"):
                raw = self.llm.chat(
                    "你是合同类型分类器。只输出JSON：{\"type\":\"...\"}，type 必须从候选中选一个。",
                    f"候选类型：{candidates}\n\n合同文本（节选）：\n\"\"\"{contract_text[:2000]}\"\"\"")
            m = re.search(r"\{[\s\S]*\}", raw)
            if not m:
                return ""
            t = json.loads(m.group(0)).get("type", "")
            return t if t in CONTRACT_TYPE_PROFILES or t == "通用合同" else ""
        except Exception as e:
            _error_log("类型识别", f"LLM辅助识别失败（降级普通检索）：{e}")
            return ""

    def _profile(self, ctype: str) -> dict:
        return CONTRACT_TYPE_PROFILES.get(ctype, GENERIC_PROFILE)

    # ---------- 步骤2：多组扩展query批量检索 ----------
    def _batch_search(self, queries: List[str], domain: str, top_k: int = 6) -> List[dict]:
        """逐query检索（检索器内部完成：混合召回→加权融合→rerank二次打分→阈值过滤）
        并合并去重。返回 [{evidence, query}]，保留来源query便于日志与过滤。
        检索服务异常（向量库不可用等）按query计数，供上层区分"检索为空"与"检索故障"。
        【性能】检索前先批量预取全部query向量（一次模型前向替代逐条编码）。
        【性能优化开关】perf_tuning 启用 rag_parallel 方案时走并行分支（结果合并逻辑一致），
        默认关闭时走下方原始串行逻辑（完整保留）。"""
        from multi_agents import performance as perf_mod
        from multi_agents import perf_tuning
        try:
            self.rag.prefetch_query_vectors(queries)
        except Exception:
            pass  # 预取失败不阻断：单条编码路径自行兜底
        if perf_tuning.is_enabled("rag_parallel") and len(queries) > 1:
            # kind=rag：批量检索步骤承载真实检索总耗时（子步骤归 rag_sub，聚合不重复计数）
            with perf_mod.step("RAG批量检索（并行）", "rag",
                               {"queries": len(queries), "mode": "parallel"}):
                return self._batch_search_parallel(queries, domain, top_k)
        with perf_mod.step("RAG批量检索（串行）", "rag", {"queries": len(queries), "mode": "serial"}):
            return self._batch_search_serial(queries, domain, top_k)

    def _merge_search_results(self, queries: List[str], outcomes: list) -> List[dict]:
        """合并各query检索结果：按(法名,条号)去重、异常计数与召回日志（串行/并行两路共用）。"""
        merged: List[dict] = []
        seen = set()
        per_q = []
        failed = 0
        for q, (res, err) in zip(queries, outcomes):
            if err is not None:
                failed += 1
                _error_log("检索服务异常", f"query={q!r} err={err}")
                _debug_log(f"[检索异常] query={q!r} err={err}")
                continue
            per_q.append(f"{q}→{len(res.evidences)}")
            for ev in res.evidences:
                key = (ev.law_name, ev.article_no)
                if key in seen:
                    continue
                seen.add(key)
                merged.append({"evidence": ev, "query": q})
        self._last_failed_queries = failed
        _debug_log(f"[各query有效召回（阈值过滤后）] {', '.join(per_q)}" if per_q else "[各query有效召回] 全部query异常")
        return merged

    def _batch_search_serial(self, queries: List[str], domain: str, top_k: int = 6) -> List[dict]:
        """原始串行检索逻辑（默认路径，逻辑不变）"""
        outcomes = []
        for q in queries:
            try:
                outcomes.append((self.rag.search(q, top_k=top_k, agent_domain=domain), None))
            except Exception as e:
                outcomes.append((None, e))
        return self._merge_search_results(queries, outcomes)

    def _batch_search_parallel(self, queries: List[str], domain: str, top_k: int = 6) -> List[dict]:
        """【性能优化】并行版批量检索：多query并发送入检索器（仅 rag_parallel 方案启用时走到此分支）。
        结果合并/去重/异常计数逻辑与串行版完全一致；结果按原query顺序组装，与串行输出等价。"""
        from concurrent.futures import ThreadPoolExecutor

        def _one(q: str):
            try:
                return self.rag.search(q, top_k=top_k, agent_domain=domain), None
            except Exception as e:  # 与串行版一致：单query异常计数，不中断其它query
                return None, e

        workers = min(4, len(queries))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            outcomes = list(ex.map(_one, queries))
        merged = self._merge_search_results(queries, outcomes)
        _debug_log(f"[并行检索×{workers}] 完成合并{len(merged)}条")
        return merged

    # ---------- 步骤3：后过滤——剔除与当前合同业务无关的法条噪声 ----------
    _TOK_CACHE_MAX = 512

    def _tokens(self, text: str) -> set:
        """统一分词：jieba词 + bigram兜底（三方同粒度，避免'免责条款'整串对不上词被误剔）。
        【性能】带LRU缓存：法条chunk与合同全文在一次审查里会被多轮过滤/排序反复分词，
        同一文本只算一次。"""
        key = text or ""
        hit = self._tok_cache.get(key)
        if hit is not None:
            return hit
        toks = set()
        try:
            import jieba
            toks |= {t for t in jieba.lcut(text or "") if len(t) >= 2}
        except Exception:
            pass
        s = re.sub(r"[\s，。、；：（）()「」『』《》""''\"']", "", text or "")
        toks |= {s[i:i + 2] for i in range(0, max(len(s) - 1, 0))}
        self._tok_cache[key] = toks
        if len(self._tok_cache) > self._TOK_CACHE_MAX:
            self._tok_cache.popitem(last=False)  # 淘汰最早缓存（LRU）
        return toks

    def _post_filter(self, chunks: List[dict], contract_text: str, profile: dict) -> Tuple[List[dict], List[str]]:
        exclude_terms = profile.get("exclude", [])
        contract_toks = self._tokens(contract_text)
        # 检索query核心词（剔除"民法典/民事诉讼法"等泛词，只留业务词）
        stop = {"民法典", "民事诉讼法", "合同法", "法律", "规定"}
        query_toks = set()
        for item in chunks:
            for t in self._tokens(item["query"]):
                if t not in stop:
                    query_toks.add(t)

        kept, dropped = [], []
        for item in chunks:
            text = item["evidence"].text
            if any(t in text for t in exclude_terms):
                dropped.append(f"[业务不符] {item['evidence'].law_name}{item['evidence'].article_no} "
                               f"命中剔除词{exclude_terms}：{text[:40]}…")
                continue
            text_toks = self._tokens(text)
            # 保留条件：与合同正文有词面交集，或与检索query业务词有交集
            if (text_toks & contract_toks) or (text_toks & query_toks):
                kept.append(item)
            else:
                dropped.append(f"[低相关] {item['evidence'].law_name}{item['evidence'].article_no}"
                               f"：{text[:40]}…")
        return kept, dropped

    # ---------- 步骤4：法条不足 → 补充检索重试 ----------
    @staticmethod
    def parse_focus(focus: str) -> List[str]:
        """解析用户自定义关注点：支持中英文逗号/顿号/分号/空格分隔，去空去重，最多8个"""
        if not focus:
            return []
        terms = [t.strip() for t in re.split(r"[,，、;；\s]+", focus) if t.strip()]
        seen, out = set(), []
        for t in terms:
            if t not in seen:
                seen.add(t)
                out.append(t)
        return out[:8]

    def retrieve_law_set(self, contract_text: str, focus_terms: Optional[List[str]] = None) -> Tuple[str, List[RetrievedEvidence]]:
        """返回 (调试日志文本, 过滤后法条集合)。
        【Query改写】开关 config.QUERY_REWRITE_ENABLED：开 = 基础query之外，
        先用LLM从合同片段提取法律关键信息生成2-3条扩展query，原始+改写一起送混合检索；
        关 = 完全复用旧逻辑（仅基础query + 补充重试），零额外LLM调用。"""
        ctype = self.detect_contract_type(contract_text)
        profile = self._profile(ctype)
        domain = profile["domain"]
        base_queries = list(profile["queries"])
        _debug_log(f"\n===== 合同审查检索 {datetime.now():%Y-%m-%d %H:%M:%S} =====")
        _debug_log(f"[类型识别] {ctype}")
        _debug_log(f"[原始query列表] {base_queries}")

        # ---- Query改写（可开关；【性能优化开关】perf_tuning 启用 skip_query_rewrite 方案时同样跳过，
        #      省一次大模型调用；两个开关任一关闭即完全不进入本分支，原始改写逻辑保留） ----
        queries = list(base_queries)
        from multi_agents import performance as perf_mod
        from multi_agents import perf_tuning
        if config.QUERY_REWRITE_ENABLED and not perf_tuning.is_enabled("skip_query_rewrite"):
            from multi_agents.query_rewriter import QueryRewriter
            with perf_mod.step("Query改写（大模型生成扩展检索词）", "other"):
                rewritten, note = QueryRewriter(self.llm).rewrite(contract_text, ctype)
            _debug_log(f"[Query改写] 开关=开｜{note}")
            if rewritten:
                queries += rewritten
                _debug_log(f"[改写query列表] {rewritten}")
        else:
            _debug_log("[Query改写] 开关=关（复用旧检索逻辑）" if not perf_tuning.is_enabled("skip_query_rewrite")
                       else "[Query改写] 已按优化方案跳过（skip_query_rewrite）")

        # ---- 用户关注点：每个关注点生成一条定向检索query，与基础/改写query一起送混合检索 ----
        focus_terms = focus_terms or []
        if focus_terms:
            focus_queries = [f"民法典 {t}" for t in focus_terms]
            queries += [q for q in focus_queries if q not in queries]
            _debug_log(f"[用户关注点] {focus_terms} → 定向query：{focus_queries}")

        raw = self._batch_search(queries, domain)
        # 场景1：向量库检索全部异常（服务不可用）→ 与"知识库没有相关法条"区分提示
        if not raw and getattr(self, "_last_failed_queries", 0) >= len(queries) and queries:
            raise ReviewBlockedError("知识库检索服务暂时不可用，请稍后重试；多次失败请联系管理员检查检索服务")
        _debug_log(f"[原始chunk列表] 共{len(raw)}条：")
        for it in raw:
            e = it["evidence"]
            _debug_log(f"    - ({it['query']}) {e.law_name}{e.article_no} score={e.score:.4f} {e.text[:36]}…")

        from multi_agents import performance as perf_mod
        with perf_mod.step("数据格式化·噪声法条后过滤", "fmt", {"raw": len(raw)}):
            kept, dropped = self._post_filter(raw, contract_text, profile)
        for d in dropped:
            _debug_log(f"    [剔除] {d}")
        _debug_log(f"[第一轮过滤后法条] {len(kept)}条")

        # 补充检索：拓展关键词二次查询（耗时由内层 RAG批量检索 步骤记录，避免重复计数）
        if len(kept) < config.CONTRACT_MIN_LAWS:
            supp = list(profile.get("supplement", []))
            _debug_log(f"[补充检索触发] 过滤后{len(kept)} < {config.CONTRACT_MIN_LAWS}，拓展query={supp}")
            raw2 = self._batch_search([q for q in supp if q not in queries], domain)
            kept2, dropped2 = self._post_filter(raw2, contract_text, profile)
            existing = {(i["evidence"].law_name, i["evidence"].article_no) for i in kept}
            added = [i for i in kept2 if (i["evidence"].law_name, i["evidence"].article_no) not in existing]
            for d in dropped2:
                _debug_log(f"    [剔除·补充轮] {d}")
            _debug_log(f"[补充检索新增法条] {len(added)}条")
            kept += added

        laws = [i["evidence"] for i in kept]
        _debug_log(f"[最终法条集合] 共{len(laws)}条：" +
                   ("、".join(f"{e.article_no}" for e in laws[:40])))
        return ctype, laws

    # ---------- 长合同处理：按条款边界分段 ----------
    @staticmethod
    def split_contract_segments(text: str) -> List[dict]:
        """短合同（≤阈值）→ 单段（保持原有一次性全文审查逻辑）；
        长合同 → 在条款边界（行首"第X条"）切分为若干段，绝不从条款中间截断，
        每段记录原文位置（起始字符下标 + 首末条款标题）。"""
        if not text:
            return []
        if len(text) <= config.CONTRACT_LONG_THRESHOLD:
            return [{"title": "全文", "start": 0, "text": text}]
        starts = [0] + [m.start() for m in re.finditer(
            r"(?m)^[ \t]*第[零一二三四五六七八九十百千0-9〇]+条", text)]
        spans = []
        seg_start = starts[0]
        for s in starts[1:]:
            if s - seg_start >= config.CONTRACT_SEGMENT_CHARS:
                spans.append((seg_start, s))
                seg_start = s
        spans.append((seg_start, len(text)))
        segs = []
        for a, b in spans:
            body = text[a:b]
            heads = re.findall(r"(?m)^[ \t]*(第[零一二三四五六七八九十百千0-9〇]+条[^\n]*)", body)
            if heads:
                first = heads[0].split()[0].strip()
                last = heads[-1].split()[0].strip()
                title = first if first == last else f"{first}~{last}"
            else:
                title = "前言部分"
            segs.append({"title": title, "start": a, "text": body})
        return segs

    def _call_llm(self, user: str, stream_callback=None, max_retries: Optional[int] = None) -> str:
        """统一LLM调用入口（异常协议）：
        - LLMConfigError → "未配置LLM_API_KEY"拦截提示；
        - 超时/限流 → 自动重试（默认最多2次，间隔递增），杜绝死循环消耗API；
          max_retries 显式传 0 时禁用内部重试（供外层Guard/解析重试循环的第2次起使用，
          避免 外层3次×内部3次 的重试放大，单段最坏调用量从9次压到5次）；
        - 其它调用失败 → "大模型服务暂时不可用"；
        - stream_callback 非空时走流式模式（P0-3），逐字回调供前端实时预览；
        任何异常都不透出后端堆栈，原始报错写入 data/business_errors.log。"""
        import time
        from llm_client import (LLMConfigError, LLMTimeoutError, LLMRateLimitError,
                                LLMCallError, LLMContextOverflowError)
        from multi_agents import performance as perf_mod
        if max_retries is None:
            max_retries = config.LLM_CALL_MAX_RETRIES
        for attempt in range(max_retries + 1):  # 首次 + 最多max_retries次重试
            try:
                with perf_mod.llm_purpose("大模型·合同审查生成"):
                    raw = self.llm.chat(SYSTEM_REVIEW_PROMPT, user,
                                        stream_callback=stream_callback, json_mode=True)
            except LLMConfigError as e:
                raise ReviewBlockedError(e.user_notice)
            except LLMContextOverflowError as e:
                # token超限（合同+法条总长超模型上下文）：不重试，提示拆分文档
                _debug_log(f"[⚠️token超限] {e}")
                raise ReviewBlockedError(config.DOC_TOO_LONG_NOTICE)
            except (LLMTimeoutError, LLMRateLimitError) as e:
                kind = "超时" if isinstance(e, LLMTimeoutError) else "限流"
                if attempt < max_retries:
                    wait = 2 * (attempt + 1)
                    _error_log(f"LLM{kind}", f"第{attempt + 1}次失败，{wait}s后重试（上限{max_retries}次）｜{e}")
                    time.sleep(wait)
                    continue
                _error_log(f"LLM{kind}", f"重试{max_retries}次仍失败")
                raise ReviewBlockedError(e.user_notice)
            except LLMCallError as e:
                # 其它调用失败：不重试（避免无意义消耗），友好提示 + 日志留痕
                _error_log("LLM调用失败", str(e))
                raise ReviewBlockedError("大模型服务暂时不可用，请稍后重试")
            # token超限检查改在解析侧（模型正常返回即进入解析；此前的字符串前缀判定已由异常协议取代）
            return raw
        raise ReviewBlockedError("大模型服务暂时不可用，请稍后重试")

    def _review_segment(self, doc_name: str, our_role: str, ctype: str, laws: List[RetrievedEvidence],
                        seg: dict, seg_idx: int, total: int, contract_text: str = "",
                        stream_callback=None) -> Tuple["ContractReviewReport", str]:
        """审查单个分段：内置后置Guard校验（每段最多重试 POST_GUARD_MAX_RETRIES 次）"""
        from multi_agents.post_guard import PostGuardAgent
        from multi_agents import performance as perf_mod
        if laws:
            # 【P1-1】法条带上修订版本与有效状态，供模型在依据中感知时效性
            law_ctx = "\n".join(
                f"[法条{i}] {e.law_name} {e.article_no}（{e.chapter}）：{e.text}"
                f"{_law_meta_badge(e)}" for i, e in enumerate(laws, 1))
            law_ctx_note = (f"以下为RAG从本地知识库检索到的全部法条原文（你只能引用这些法条，禁止使用其他任何法律知识）：\n"
                            f"{law_ctx}\n\n")
        else:
            # 【2026-09-12 修复】RAG完全未检索到法条：不终止审查，明确告知模型如实声明
            law_ctx_note = ("⚠️ 本次RAG未从本地知识库检索到任何相关法条。你不得引用任何法条编号、"
                            "法律名称或法条原文（禁止使用内置记忆）；每条风险的风险解读必须写明"
                            "【缺少相关法条支撑，无法判定该条风险】，仅从通俗风险提示角度分析。\n\n")
        retry_note = ""
        last_fail_notice = GENERIC_FAIL_NOTICE
        pg = PostGuardAgent()
        for attempt in range(config.POST_GUARD_MAX_RETRIES + 1):
            user = (f"待审合同超长，已按条款边界拆分为{total}段，当前只审查第{seg_idx}/{total}段"
                    f"（原文位置：{seg['title']}，原文第{seg['start']}字符起）。"
                    f"只针对本段内容输出风险，不要臆造本段之外的条款：\n"
                    f"《{doc_name}》 我方身份：{our_role}，合同类型：{ctype}\n"
                    f"\"\"\"{seg['text']}\"\"\"\n\n"
                    f"{law_ctx_note}"
                    "请严格按系统指令输出本段审查报告。")
            if retry_note:
                user += f"\n\n【重新生成要求】{retry_note}"
            # 第2次起为外层重试：禁用内部超时重试，防止 外层×内部 重试放大（首次保留完整重试）
            raw = self._call_llm(user, stream_callback=stream_callback,
                                 max_retries=0 if attempt > 0 else None)
            # 场景3：结构化解析失败 → 携带格式纠正提示有限重试（最多2次），仍失败给友好提示
            with perf_mod.step("数据格式化·报告结构化解析", "fmt", {"segment": seg_idx}):
                report = self._parse_report(raw, doc_name, our_role, laws, seg["text"])
            if not report.clauses:
                _error_log("解析失败", f"分段{seg_idx}第{attempt + 1}次解析0条风险，输出头部：{raw[:160]!r}")
                last_fail_notice = "本次审查结果解析失败，请重试一次；多次失败请联系管理员"
                retry_note = FORMAT_RETRY_NOTE
                continue
            # 原文位置：段内定位 + 段起始偏移 → 换算为全文位置
            self._locate_positions(report, seg["text"], base_offset=seg["start"])
            with perf_mod.step(f"后置Guard校验（第{seg_idx}段·第{attempt + 1}次）", "guard",
                               {"segment": seg_idx}):
                post = pg.check(raw, report.model_dump(), laws, attempt=attempt + 1,
                                contract_text=contract_text)
            if post.passed:
                return report, raw
            # 【2026-09-12 修复】最终尝试仍仅存在"引用超出检索证据池"类软性问题（无篡改/无逻辑冲突）：
            # 降级放行——补诚实声明标注仅供参考，不终止整段审查（真幻觉/逻辑冲突仍硬拦截）
            if attempt >= config.POST_GUARD_MAX_RETRIES and post.only_soft:
                from multi_agents.post_guard import sanitize_unverified_clauses
                n = sanitize_unverified_clauses(report)
                _debug_log(f"[分段{seg_idx}后置Guard降级放行] 仅{len(post.rejected)}处软性引用问题"
                           f"（{n}条已标注缺少法条支撑仅供参考），不终止审查")
                return report, raw
            _guard_note = "；".join(r.reason[:40] for r in post.rejected[:3])
            # 明确列出被驳回的条号，让模型换用集合内法条或如实声明缺少依据
            bad_nos = sorted({r.content for r in post.rejected
                              if r.layer == 1 and r.content.startswith("第") and r.content.endswith("条")})
            _debug_log(f"[分段{seg_idx}后置Guard驳回·第{attempt + 1}次] {_guard_note}")
            retry_note = ("上一次输出未通过独立后置校验（" +
                          _guard_note + "）。"
                          + (f"以下条号不在本次RAG检索结果中，严禁再引用：{'、'.join(bad_nos)}。" if bad_nos else "")
                          + "你只能引用本次上下文给出的RAG法条原文，严禁引用任何其它法条或编号，"
                          "风险解读不得与所引法条矛盾；确无对应法条时 legal_law/legal_article/legal_text 填空字符串"
                          "且 interpretation 以【缺少相关法条支撑，无法判定该条风险】开头，"
                          "请重新完整输出本段审查报告（严格按系统指令输出单个JSON对象）。")
        raise ReviewBlockedError(last_fail_notice)

    def _review_segments_parallel(self, doc_name: str, our_role: str, ctype: str,
                                  laws: List[RetrievedEvidence], segs: List[dict],
                                  contract_text: str) -> Tuple[List[tuple], List[str]]:
        """【性能优化】并行版分段审查：各段并发调用大模型（仅 parallel_segments 方案启用时走到此分支）。
        每段的审查/解析/后置Guard重试逻辑复用 _review_segment 原实现（子线程各自实例化，无共享写状态）；
        结果严格按原文段顺序收集，与串行版输出等价。任一段最终失败（ReviewBlockedError）时，
        与串行版一致向上抛出拦截。"""
        from concurrent.futures import ThreadPoolExecutor
        from multi_agents import performance as perf_mod
        results: List[Optional[tuple]] = [None] * len(segs)
        raws: List[Optional[str]] = [""] * len(segs)
        workers = min(3, len(segs))

        def _one(idx: int, seg: dict):
            return self._review_segment(doc_name, our_role, ctype, laws, seg, idx + 1,
                                        len(segs), contract_text=contract_text)

        with perf_mod.step("长合同分段审查（并行）", "other",
                           {"segments": len(segs), "workers": workers}):
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futures = {i: ex.submit(_one, i, seg) for i, seg in enumerate(segs)}
                # 按原文段顺序逐个取结果（全部段已并发执行）；任一段最终失败则向上抛出拦截
                for i in sorted(futures):
                    rep, raw = futures[i].result()
                    results[i] = (rep, raw)
                    raws[i] = f"===== 第{i + 1}段（{segs[i]['title']}）模型原始输出 =====\n{raw}"
        return results, raws

    @staticmethod
    def _span_sim(a: str, b: str) -> float:
        """两段合同原文片段的4-gram相似度（取"短片段被包含率"：
        同一风险在不同段被引用时，一处常带条款头/更长上下文，包含率比双向对称率更稳）"""
        na, nb = _norm_span(a), _norm_span(b)
        if not na or not nb:
            return 0.0
        ga = {na[i:i + 4] for i in range(0, max(len(na) - 3, 0))} if len(na) > 3 else {na}
        gb = {nb[i:i + 4] for i in range(0, max(len(nb) - 3, 0))} if len(nb) > 3 else {nb}
        if not ga or not gb:
            return 0.0
        return len(ga & gb) / min(len(ga), len(gb))

    def _merge_reports(self, results: List[tuple], segs: List[dict], doc_name: str,
                       our_role: str, laws: List[RetrievedEvidence]) -> "ContractReviewReport":
        """合并各分段报告：条款位置标注进 clause_id → 风险点去重（原文片段相似且同等级）→ 全文总报告"""
        all_clauses: List[ClauseRisk] = []
        for (rep, _raw), seg in zip(results, segs):
            k = 0
            for c in rep.clauses:
                k += 1
                c.clause_id = f"[{seg['title']}] 风险{k}"
                all_clauses.append(c)
        # 去重：原文片段4-gram相似≥0.75 且 风险等级相同 → 视为同一风险，合并解读/建议/证据
        deduped: List[ClauseRisk] = []
        for c in all_clauses:
            target = None
            for d in deduped:
                if d.risk_level == c.risk_level and self._span_sim(d.quoted_span, c.quoted_span) >= 0.75:
                    target = d
                    break
            if target is None:
                deduped.append(c)
                continue
            if len(c.risk_interpretation) > len(target.risk_interpretation):
                target.risk_interpretation = c.risk_interpretation
            if len(c.suggestion) > len(target.suggestion):
                target.suggestion = c.suggestion
            have = {(e.law_name, e.article_no) for e in target.evidences}
            for e in c.evidences:
                if (e.law_name, e.article_no) not in have:
                    target.evidences.append(e)

        n_high = sum(1 for c in deduped if c.risk_level == "高风险")
        n_med = sum(1 for c in deduped if c.risk_level == "中风险")
        n_low = sum(1 for c in deduped if c.risk_level == "低风险")
        grade_rank = {"A": 0, "B": 1, "C": 2, "D": 3}
        worst = max((r.fairness.grade for r, _ in results if r.fairness), key=lambda g: grade_rank.get(g, 2))
        seg_titles = "、".join(s["title"] for s in segs)
        return ContractReviewReport(
            doc_name=doc_name, our_role=our_role,
            clauses=deduped,
            risk_summary=RiskSummary(total=len(deduped), high=n_high, medium=n_med, low=n_low),
            fairness=FairnessScore(
                grade=worst,
                rationale=f"全文按条款边界拆分为{len(segs)}段（{seg_titles}）逐段审查后合并，"
                          f"取各段最严格评级；合并去重前共{len(all_clauses)}条风险。"),
            overall_summary=(f"长合同分段审查：共{len(segs)}段，合并去重后风险 {len(deduped)} 处"
                             f"（🔴高 {n_high} / 🟡中 {n_med} / 🟢低 {n_low}）。"),
        )

    # ---------- 原文位置定位（程序定位，不由模型生成，保证准确） ----------
    _ART_HEAD_RE = re.compile(r"(?m)^([ \t]*第[零一二三四五六七八九十百千0-9〇]+条[^\n]*)")

    def _locate_positions(self, report: "ContractReviewReport", contract_text: str,
                          base_offset: int = 0, index_map: Optional[List[int]] = None) -> None:
        """给每条风险标记原文大致位置：所在条款标题 + 原文约第N字。
        在合同全文中直接查找 quoted_span（逐级缩短探测长度），定位失败留空由前端兜底。
        index_map：清理文本→用户原文的字符映射（预处理配套）；提供时条款标题在干净文本上
        匹配（原文条款号可能夹杂零宽字符导致失配），字数偏移换算为用户原文偏移。"""
        heads = [(m.start(1), m.group(1).strip()) for m in
                 self._ART_HEAD_RE.finditer(contract_text)]
        for c in report.clauses:
            quote = (c.quoted_span or "").strip()
            probe = ""
            idx = -1
            for L in (24, 16, 10, 8):
                if len(quote) >= max(L, 4):
                    probe = quote[:L]
                    idx = contract_text.find(probe)
                    if idx >= 0:
                        break
            if idx < 0:
                c.position = ""
                continue
            head = "前言"
            for start, h in heads:
                if start <= idx:
                    head = h.split()[0] if h.split() else h
                else:
                    break
            orig_idx = index_map[idx] if index_map and idx < len(index_map) else base_offset + idx
            c.position = f"{head} · 原文约第{orig_idx}字"

    # ---------- 残缺法条检测（残缺/截断片段不送大模型，防止误判） ----------
    _HDR_LINE = re.compile(
        r"^\s*(第[零一二三四五六七八九十百千0-9]{1,4}(?:编|分编|章|节)|附\s*则)"
        r"(\s*[^\n，。；！？]{0,14})?\s*$")

    @classmethod
    def _strip_trailing_headers(cls, text: str) -> str:
        """剥离粘连在法条末尾的编/分编/章/节标题行（docx提取常见，条文本身完整）。
        仅匹配整行均为标题（可带短标题词，不含句读）；"第X条…"条款行不会被误剥。"""
        lines = text.split("\n")
        while lines and cls._HDR_LINE.match(lines[-1].strip()):
            lines.pop()
        return "\n".join(lines).strip()

    @classmethod
    def _incomplete_reason(cls, text: str) -> str:
        """判断法条片段是否残缺/截断，返回原因；完整返回空串。规则保守，只拦明显残缺：
        - 内容过短（<8字）：不足以构成完整法条；
        - 结尾省略号：引用被省略或截断；
        - 结尾非句末标点（法条正文必然以。！？收尾）：逗号截断/分项被拦腰截断等；
        - 括号不配对：（一）（二）分项缺失闭合。"""
        t = cls._strip_trailing_headers((text or "").strip())
        if len(t) < 8:
            return "内容过短，疑似残缺"
        if re.search(r"(……|\.{3,})\s*$", t):
            return "结尾省略号，疑似截断"
        if not re.search(r"[。！？][”’」』》〉]*$", t):
            return "结尾非句末标点，疑似截断"
        if t.count("（") != t.count("）"):
            return "括号不配对，疑似分项截断"
        return ""

    def _filter_incomplete(self, laws: List[RetrievedEvidence]) -> Tuple[List[RetrievedEvidence], List[str]]:
        """剔除残缺/截断严重的法条片段。返回 (完整法条, 剔除明细)。
        尾部粘连的编/章节标题行先剥离（不是残缺，是提取粘连），剥离后仍不合格才剔除。"""
        complete, dropped = [], []
        for e in laws:
            cleaned = self._strip_trailing_headers(e.text)
            reason = self._incomplete_reason(cleaned)
            if reason:
                dropped.append(f"{e.law_name}{e.article_no}[{reason}]")
                continue
            if cleaned != e.text:
                e.text = cleaned  # 送模文本去除粘连标题，知识库源文件不动
            complete.append(e)
        if dropped:
            _debug_log(f"[残缺法条过滤] 剔除{len(dropped)}条："
                       + "；".join(dropped[:6]) + ("…" if len(dropped) > 6 else ""))
        return complete, dropped

    # ---------- 送入大模型前的片段过滤（去重 → 相关度排序 → 上下文预算截断） ----------
    def _filter_for_llm(self, laws: List[RetrievedEvidence], contract_text: str,
                        focus_terms: Optional[List[str]] = None) -> List[RetrievedEvidence]:
        """RAG召回完成、送入大模型之前的最后一道过滤：
        1. 文本级去重：同一法条原文（归一化前120字相同）只保留一条；
        2. 相关度排序：用户关注点命中数优先 → 与合同正文词面交集数次之 → 检索得分再次；
        3. 上下文预算：法条文本总长超过 CONTRACT_LAW_CTX_BUDGET 时，从低相关开始截断，
           避免塞入大量无关材料诱发幻觉。
        全程记录过滤前后变化到调试日志。"""
        n0 = len(laws)
        focus_terms = focus_terms or []
        # 1) 文本级去重
        seen_text = set()
        deduped = []
        for e in laws:
            key = re.sub(r"\s", "", e.text)[:120]
            if key in seen_text:
                continue
            seen_text.add(key)
            deduped.append(e)
        n1 = len(deduped)
        # 2) 相关度排序（关注点命中的法条优先，确保预算截断时用户关心的法条留到最后被丢弃）
        ctoks = self._tokens(contract_text)

        def rel(e: RetrievedEvidence):
            focus_hits = sum(1 for t in focus_terms if t in e.text)
            return (focus_hits, len(self._tokens(e.text) & ctoks), round(float(e.score), 4))
        deduped.sort(key=rel, reverse=True)
        # 3) 上下文预算截断
        budget = config.CONTRACT_LAW_CTX_BUDGET
        kept, total = [], 0
        for e in deduped:
            cost = len(e.text) + len(e.law_name) + len(e.article_no) + 20
            if kept and total + cost > budget:
                continue
            total += cost
            kept.append(e)
        n2 = len(kept)
        _debug_log(f"[送审前过滤] 原始{n0}条 → 文本去重后{n1}条（去重{n0 - n1}条）"
                   f"→ 上下文预算{budget}字截断后{n2}条（法条文本约{total}字）")
        return kept

    # ---------- 步骤5+6：组装上下文并调 DeepSeek 分析 ----------
    def review(self, doc_name: str, contract_text: str, our_role: str,
               retry_note: str = "", focus: str = "", stream_callback=None):
        """返回 (ContractReviewReport, 模型原始输出raw拼接)。
        focus：用户自定义关注点（逗号/空格分隔，可空）——融入检索定向与报告排序，不填走原流程。
        - 短合同（≤CONTRACT_LONG_THRESHOLD）：保持原有单次全文审查逻辑；
        - 长合同：按条款边界分段 → 逐段审查（每段内置后置Guard校验+重试）
          → 记录原文位置 → 合并去重输出一份完整报告；
        raw 交给后置Guard做第一层幻觉校验（引用条号必须来自本次RAG召回）。
        retry_note 非空时为重试纠正提示（Router在后置Guard驳回后追加）。
        无法满足前置条件时 raise ReviewBlockedError（绝不输出占位报告）。"""
        if not contract_text or not contract_text.strip():
            raise ReviewBlockedError("合同内容为空，无法审查。")
        if self.llm.offline:
            raise ReviewBlockedError(
                "未配置 LLM_API_KEY：合同审查由 DeepSeek 外接API驱动，请在项目根目录复制 "
                ".env.example 为 .env 填入 LLM_API_KEY 后重启服务。")

        focus_terms = self.parse_focus(focus)

        # 步骤1-4：类型识别 + 多query检索 + 过滤 + 补充重试（全文检索一次，各段共用同一法条集合）
        ctype, laws = self.retrieve_law_set(contract_text, focus_terms=focus_terms)
        # 【2026-09-12 修复】RAG检索不到法条不再终止审查：继续执行，
        # 报告输出"部分法条未检索到，部分风险仅供参考"提示（原终止逻辑删除）
        # 残缺/截断片段直接过滤，绝不作为判断依据送入大模型
        from multi_agents import performance as perf_mod
        with perf_mod.step("数据格式化·残缺法条过滤", "fmt", {"input": len(laws)}):
            laws, incomplete = self._filter_incomplete(laws)
        if incomplete:
            # 检索到残缺法条：剔除后照常审查（原有"全部残缺即终止"逻辑不再阻断流程）
            _error_log("残缺法条", f"剔除{len(incomplete)}条残缺法条，剩余{len(laws)}条送入大模型")
        # 送入大模型前：片段去重 + 相关度排序 + 上下文预算截断（防止大量无关材料诱发幻觉）
        with perf_mod.step("数据格式化·送审前过滤（去重/排序/预算截断）", "fmt", {"input": len(laws)}):
            laws = self._filter_for_llm(laws, contract_text, focus_terms=focus_terms)

        # 有效法条过少/完全缺失：如实告知"部分法条未检索到，部分风险仅供参考"，绝不许模型编造补位，
        # 也不再终止审查（继续输出报告，前端展示黄色警告）
        # （提示随报告返回前端展示；System Prompt 已强制：法条不足必须写"缺少对应法律依据，无法判定本条风险"）
        shortage_notice = ""
        if not laws:
            shortage_notice = config.PARTIAL_LAW_NOTICE
            _debug_log(f"[⚠️法条不足] 检索到0条：{shortage_notice}（不终止，继续审查）")
        elif len(laws) < config.CONTRACT_LAW_SHORTAGE:
            shortage_notice = config.LAW_SHORTAGE_NOTICE
            _debug_log(f"[⚠️法条不足] 过滤后仅{len(laws)}条 < {config.CONTRACT_LAW_SHORTAGE}：{shortage_notice}")

        # 长合同：按条款边界分段送审（防止几万字符一次性丢进大模型）
        segs = self.split_contract_segments(contract_text)
        if len(segs) > config.CONTRACT_MAX_SEGMENTS:
            _debug_log(f"[⚠️分段超限] 需要{len(segs)}段 > 上限{config.CONTRACT_MAX_SEGMENTS}")
            raise ReviewBlockedError(config.DOC_TOO_LONG_NOTICE)
        _debug_log(f"[分段] 合同{len(contract_text)}字符 → {len(segs)}段："
                   + "、".join(f"{s['title']}({len(s['text'])}字)" for s in segs))

        if len(segs) == 1:
            # ---- 短合同：原有单次全文审查路径（逻辑不变） ----
            if laws:
                # 【P1-1】法条带上修订版本与有效状态，供模型在依据中感知时效性
                law_ctx = "\n".join(
                    f"[法条{i}] {e.law_name} {e.article_no}（{e.chapter}）：{e.text}"
                    f"{_law_meta_badge(e)}" for i, e in enumerate(laws, 1))
                law_ctx_note = (f"以下为RAG从本地知识库检索到的全部法条原文（你只能引用这些法条，禁止使用其他任何法律知识）：\n"
                                f"{law_ctx}\n\n")
            else:
                # 【2026-09-12 修复】RAG完全未检索到法条：不终止审查，明确告知模型如实声明
                law_ctx_note = ("⚠️ 本次RAG未从本地知识库检索到任何相关法条。你不得引用任何法条编号、"
                                "法律名称或法条原文（禁止使用内置记忆）；每条风险的风险解读必须写明"
                                "【缺少相关法条支撑，无法判定该条风险】，仅从通俗风险提示角度分析。\n\n")
            user = (f"待审合同（完整全文，逐段扫描，不许遗漏）：\n《{doc_name}》 我方身份：{our_role}，"
                    f"合同类型：{ctype}\n"
                    f"\"\"\"{contract_text}\"\"\"\n\n"
                    f"{law_ctx_note}"
                    "请严格按系统指令输出完整审查报告。")
            if retry_note:
                user += f"\n\n【重新生成要求】{retry_note}"
            # 场景3：结构化解析失败 → 格式纠正提示有限重试（最多2次），仍失败给友好提示
            fmt_note = ""
            report, raw = None, ""
            for attempt in range(config.LLM_CALL_MAX_RETRIES + 1):
                u = user + (f"\n\n【重新生成要求】{fmt_note}" if fmt_note else "")
                # 第2次起为外层重试：禁用内部超时重试，防止重试放大（首次保留完整重试）
                raw = self._call_llm(u, stream_callback=stream_callback,
                                     max_retries=0 if attempt > 0 else None)
                with perf_mod.step("数据格式化·报告结构化解析", "fmt"):
                    report = self._parse_report(raw, doc_name, our_role, laws, contract_text)
                if report.clauses:
                    self._locate_positions(report, contract_text)
                    break
                _error_log("解析失败", f"第{attempt + 1}次解析0条风险，输出头部：{raw[:160]!r}")
                fmt_note = FORMAT_RETRY_NOTE
            else:
                raise ReviewBlockedError("本次审查结果解析失败，请重试一次；多次失败请联系管理员")
        else:
            # ---- 长合同：逐段审查（每段内置后置Guard）→ 记录原文位置 → 合并去重 ----
            # 【性能优化开关】perf_tuning 启用 parallel_segments 方案时走并行分支
            # （各段并发调用大模型，结果仍按原文段顺序合并，报告内容与串行一致）；
            # 默认关闭时走下方原始串行逻辑（完整保留）。
            from multi_agents import perf_tuning
            if perf_tuning.is_enabled("parallel_segments") and len(segs) > 1:
                results, raws = self._review_segments_parallel(doc_name, our_role, ctype, laws,
                                                               segs, contract_text)
            else:
                with perf_mod.step("长合同分段审查（串行）", "other", {"segments": len(segs)}):
                    results = []
                    raws = []
                    for i, seg in enumerate(segs, 1):
                        rep, raw = self._review_segment(doc_name, our_role, ctype, laws, seg, i,
                                                        len(segs), contract_text=contract_text,
                                                        stream_callback=stream_callback)
                        results.append((rep, raw))
                        raws.append(f"===== 第{i}段（{seg['title']}）模型原始输出 =====\n{raw}")
            report = self._merge_reports(results, segs, doc_name, our_role, laws)
            raw = "\n".join(raws)

        # 用户关注点：涉及关注点的风险排到报告前面（稳定排序，其余保持原顺序）
        if focus_terms:
            def is_focus(c: ClauseRisk) -> int:
                blob = f"{c.quoted_span}{c.risk_interpretation}{c.clause_text}{c.risk_type}"
                return 0 if any(t in blob for t in focus_terms) else 1
            report.clauses.sort(key=is_focus)
            n_focus = sum(1 for c in report.clauses if is_focus(c) == 0)
            if n_focus:
                report.overall_summary = (f"已优先展示您关注的{'、'.join(focus_terms[:4])}；"
                                          + report.overall_summary)
            _debug_log(f"[关注点排序] {n_focus}/{len(report.clauses)} 条风险涉及关注点，已前置")

        report.doc_type = ctype  # 前置类型识别结果（辅助信息，前端报告顶部展示）
        report.business_mode = "A"
        if shortage_notice:
            report.risk_summary.no_evidence_notice = shortage_notice
            report.overall_summary = (report.overall_summary + "　⚠️" + shortage_notice).strip()
        return report, raw

    # ---------- 报告解析（P0-4：JSON Mode结构化输出为主路径，旧正则解析仅作异常兜底） ----------
    # 条目级套话剥除（Prompt 已禁止，此处兜底）：只在句尾剥（断言保证前一句标点保留）
    _BOILER_EOL_RE = re.compile(
        r"(?<=[。；;])\s*(?:请注意)?(?:建议)?(?:您)?咨询专业(?:律师|人士)[^。；\n]*[。。;；]?\s*$"
        r"|(?<=[。；;])\s*本报告(?:仅供参考|不构成(?:任何)?法律建议)[^。；\n]*[。。;；]?\s*$"
        r"|(?<=[。；;])\s*以上(?:内容|分析)仅供参考[^。；\n]*[。。;；]?\s*$")

    @classmethod
    def _strip_boilerplate(cls, s: str) -> str:
        """剥除条目末尾的套话（咨询律师/仅供参考类），剥后无实质内容则原样返回"""
        if not s:
            return s
        cleaned = cls._BOILER_EOL_RE.sub("", s.strip()).strip()
        return cleaned if cleaned else s.strip()

    @staticmethod
    def _extract_json_object(raw: str):
        """从模型输出提取JSON对象：剥```json围栏、截取首个{到最后一个}；解析失败返回None"""
        if not raw:
            return None
        t = re.sub(r"^```(?:json)?\s*|\s*```\s*$", "", raw.strip(), flags=re.I)
        a, b = t.find("{"), t.rfind("}")
        if a < 0 or b <= a:
            return None
        try:
            data = json.loads(t[a:b + 1])
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None

    def _parse_report(self, raw: str, doc_name: str, our_role: str,
                      laws: List[RetrievedEvidence], contract_text: str) -> ContractReviewReport:
        """主路径：解析模型返回的JSON；解析异常时降级旧正则解析兜底，绝不崩溃。"""
        data = self._extract_json_object(raw)
        if data is not None:
            rep = self._parse_report_json(data, doc_name, our_role, laws)
            if rep is not None:
                return rep
        return self._parse_report_regex(raw, doc_name, our_role, laws, contract_text)

    @staticmethod
    def _match_evidence_by_text(legal_text: str, laws: List[RetrievedEvidence]) -> Optional[RetrievedEvidence]:
        """兜底：模型漏写条号/写法对不上时，按法条原文4-gram重叠找回RAG池内原文
        （重叠率≥0.4 视为同一法条）。原逻辑在JSON/正则两条解析路径中逐字重复，收敛于此。"""
        a = re.sub(r"[\s，。、；]", "", legal_text or "")
        if not a:
            return None
        grams = {a[i:i + 4] for i in range(0, max(len(a) - 3, 0))} if len(a) > 3 else {a}
        best, best_score = None, 0.0
        for e in laws:
            t = re.sub(r"[\s，。、；]", "", e.text)
            s = sum(1 for g in grams if g in t) / len(grams)
            if s > best_score:
                best, best_score = e, s
        return best if best_score >= 0.4 else None

    def _parse_report_json(self, data: dict, doc_name: str, our_role: str,
                           laws: List[RetrievedEvidence]) -> Optional[ContractReviewReport]:
        """JSON结构化解析：{"grade":"A|B|C|D","risks":[{quote,level,legal_law,legal_article,legal_text,interpretation,suggestion}]}
        证据映射与旧逻辑一致：模型引用条号归一化后映射回RAG池，取知识库原始法条原文作为证据。"""
        risks = data.get("risks")
        if not isinstance(risks, list):
            return None
        from legal_rag.chunking import normalize_article_no
        pool_by_no = {}
        for e in laws:
            pool_by_no.setdefault(normalize_article_no(e.article_no) or e.article_no, e)

        clauses: List[ClauseRisk] = []
        for r in risks:
            if not isinstance(r, dict):
                continue
            quoted = str(r.get("quote", "")).strip()[:300]
            level = {"高": "高风险", "中": "中风险", "低": "低风险"}.get(
                str(r.get("level", "")).strip()[:1], "")
            interp = self._strip_boilerplate(str(r.get("interpretation", "")).strip())
            sugg = str(r.get("suggestion", "")).strip()
            if not (quoted or interp):
                continue
            # 证据映射：条号归一化（"第712条"→"第七百一十二条"）映射回RAG池
            art = normalize_article_no(str(r.get("legal_article", "")).strip())
            evs = [pool_by_no[art]] if art and art in pool_by_no else []
            legal_text = str(r.get("legal_text", "")).strip()
            if not evs and legal_text:
                best = self._match_evidence_by_text(legal_text, laws)
                if best:
                    evs = [best]

            clauses.append(ClauseRisk(
                clause_id=f"风险{len(clauses) + 1}",
                clause_text=quoted,
                risk_level=level or "低风险",
                risk_type={"高风险": "条款无效", "中风险": "显失公平/可调整", "低风险": "约定模糊"}.get(level, ""),
                quoted_span=quoted,
                risk_interpretation=interp,
                suggestion=sugg,
                stance="adverse" if level in ("高风险", "中风险") else "neutral",
                plain_explanation=interp,
                risk_points=[],
                evidences=evs,
            ))

        n_high = sum(1 for c in clauses if c.risk_level == "高风险")
        n_med = sum(1 for c in clauses if c.risk_level == "中风险")
        n_low = sum(1 for c in clauses if c.risk_level == "低风险")
        grade = str(data.get("grade", "C")).strip()[:1].upper()
        summary_note = f"共识别风险 {len(clauses)} 处：🔴高 {n_high} / 🟡中 {n_med} / 🟢低 {n_low}。"
        return ContractReviewReport(
            doc_name=doc_name, our_role=our_role,
            clauses=clauses,
            risk_summary=RiskSummary(total=len(clauses), high=n_high, medium=n_med, low=n_low),
            fairness=FairnessScore(grade=grade if grade in ("A", "B", "C", "D") else "C",
                                   rationale="由 DeepSeek 按 RAG 法条出具的总体评级"),
            overall_summary=summary_note,
        )

    def _parse_report_regex(self, raw: str, doc_name: str, our_role: str,
                            laws: List[RetrievedEvidence], contract_text: str) -> ContractReviewReport:
        """【兜底】旧正则解析（仅当JSON解析失败时使用，防止程序崩溃；主路径已改JSON Mode）"""
        grade_m = re.search(r"总评级[:：]\s*([ABCD])", raw)
        cnt_m = re.search(r"总共识别风险(\d+)处[\s\S]*?高风险(\d+)处[\s\S]*?中风险(\d+)处[\s\S]*?低风险(\d+)处", raw)

        clauses: List[ClauseRisk] = []
        # 每条风险以【合同原文片段】起头
        blocks = re.split(r"【合同原文片段】", raw)[1:]
        for b in blocks:
            qm = re.search(r"[:：]?\s*([\s\S]*?)(?=【风险等级】)", b)
            quoted = (qm.group(1).strip().strip('"""') if qm else "")[:300]
            level = next((v for k, v in RISK_EMOJI_MAP.items() if k in b[:60]), "")
            if not level:
                lm = re.search(r"高|中|低", b[:60])
                level = {"高": "高风险", "中": "中风险", "低": "低风险"}.get(lm.group(0), "") if lm else ""
            lm2 = re.search(r"【检索得到法律依据】[:：]?([\s\S]*?)(?=【风险解读】)", b)
            legal_raw = lm2.group(1).strip() if lm2 else ""
            im = re.search(r"【风险解读】[:：]?([\s\S]*?)(?=【合同修改建议】)", b)
            interp = self._strip_boilerplate(im.group(1).strip() if im else "")
            sm = re.search(r"【合同修改建议】[:：]?([\s\S]*)", b)
            sugg = self._strip_boilerplate(sm.group(1).strip() if sm else "")
            if not (quoted or interp):
                continue

            # 证据映射：把模型引用的条号映射回RAG池，取**知识库原始法条原文**作为证据
            # （保证Guard"完整引用本次RAG返回原文"可程序验证，模型无法夹带私货）
            from legal_rag.chunking import normalize_article_no
            pool_by_no = {}
            for e in laws:
                pool_by_no.setdefault(e.article_no, e)
            # 条号归一化（"第712条"→"第七百一十二条"），避免阿拉伯/中文写法对不上被误判幻觉
            cited_nos = {n for n in (normalize_article_no(x) for x in re.findall(
                r"第[零一二三四五六七八九十百千0-9]+条", legal_raw)) if n}
            evs = [pool_by_no[n] for n in cited_nos if n in pool_by_no]
            if not evs:  # 兜底：模型漏写条号时按文本重叠找回
                best = self._match_evidence_by_text(legal_raw, laws)
                if best:
                    evs = [best]

            clauses.append(ClauseRisk(
                clause_id=f"风险{len(clauses) + 1}",
                clause_text=quoted,
                risk_level=level or "低风险",
                risk_type={"高风险": "条款无效", "中风险": "显失公平/可调整", "低风险": "约定模糊"}.get(level, ""),
                quoted_span=quoted,
                risk_interpretation=interp,
                suggestion=sugg,
                stance="adverse" if level in ("高风险", "中风险") else "neutral",
                plain_explanation=interp,
                risk_points=[],
                evidences=evs,
            ))

        n_high = sum(1 for c in clauses if c.risk_level == "高风险")
        n_med = sum(1 for c in clauses if c.risk_level == "中风险")
        n_low = sum(1 for c in clauses if c.risk_level == "低风险")
        # 统计以解析出的逐条清单为准；模型统计摘要仅留档于 overall_summary
        summary_note = (f"共识别风险 {len(clauses)} 处：🔴高 {n_high} / 🟡中 {n_med} / 🟢低 {n_low}。")
        if cnt_m:
            summary_note += f"（模型统计：{cnt_m.group(1)}处/高{cnt_m.group(2)}/中{cnt_m.group(3)}/低{cnt_m.group(4)}）"
        return ContractReviewReport(
            doc_name=doc_name, our_role=our_role,
            clauses=clauses,
            risk_summary=RiskSummary(total=len(clauses), high=n_high, medium=n_med, low=n_low),
            fairness=FairnessScore(grade=grade_m.group(1) if grade_m else "C",
                                   rationale="由 DeepSeek 按 RAG 法条出具的总体评级"),
            overall_summary=summary_note,
        )


def restore_original_spans(report: "ContractReviewReport", original_text: str,
                           clean_text: str, clean_map: List[int]) -> None:
    """预处理配套：模型摘抄自【清理后文本】的合同原文片段，按索引映射回填为用户原文
    （保留原文中的原有空格/字符，不改动用户原始合同文字）；找不到映射的片段保持原样。"""
    for c in getattr(report, "clauses", []) or []:
        span = (c.quoted_span or "").strip()
        if len(span) < 8 or not clean_map:
            continue
        i = clean_text.find(span[:16])
        if i < 0:
            continue
        o_start = clean_map[i]
        o_end = clean_map[min(i + len(span), len(clean_map) - 1)] + 1
        orig = original_text[o_start:o_end].strip()
        if len(orig) >= max(len(span) - 30, 4):  # 防御：回填结果明显异常则保留模型摘抄
            c.quoted_span = orig


class ReviewBlockedError(Exception):
    """合同审查被拦截（无Key/无法条/解析失败/Guard不通过）：直接返回提示，不渲染报告"""
