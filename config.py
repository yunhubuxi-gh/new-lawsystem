# -*- coding: utf-8 -*-
"""
全局配置文件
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
  5. 📌 本文件内所有模型/路径配置均为本地或离线加载（如
        EMBEDDING_MODEL/RERANKER_MODEL 强制 local_files_only），
        不配置、也不得新增任何联网采集相关的地址或开关。
================================================================
硬性强制规则（必须遵守）：
1. Guard校验Agent是必经环节，任何输出不允许绕过该校验；
2. 没有RAG检索到法条证据，绝不输出确定性法律判断；
3. 禁止编造法律编号、编造法条内容；
4. 面向非专业用户（个人/个体户/私企/央国企），优先通俗表达；
5. 输入安全过滤，拒绝处理教唆违法犯罪类输入；
6. 本原型不生成法律原始文档素材，预留导入接口，后续人工导入。
================================================================
"""
import os
from pathlib import Path

# 【新增】加载 .env（python-dotenv 已安装但此前从未被调用，导致只能靠系统环境变量配置）
try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent / ".env")
except Exception:
    pass

BASE_DIR = Path(__file__).resolve().parent

# ---------- LLM 模型无关配置 ----------
# 支持 DeepSeek / Qwen 等任意 OpenAI 兼容 API，方便后续更换模型
# 【合同审查专项】api_key / base_url / model 全部集中在本配置（可用 .env 覆盖），
# 后期切换模型只改这里，代码不动。
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "openai_compatible")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")          # 为空时合同审查直接拒绝输出（不降级、不出占位报告）
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-v4-flash")
LLM_TIMEOUT = int(os.getenv("LLM_TIMEOUT", "120"))

# 【防幻觉关键参数（固定，勿随意调整）】
# - temperature=0.1 / top_p=0.3：最大限度压制自由发挥；
# - 强制关闭 thinking 怘考模式：不传 reasoning_effort、不开启任何深度思考开关
#   （思考模式会破坏结构化输出并触发模型内置知识库幻觉）；
# - 只调用 OpenAI 內容 chat.completions 接口，禁止使用 Responses 接口。
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.1"))
LLM_TOP_P = float(os.getenv("LLM_TOP_P", "0.3"))
LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "8192"))  # 需容纳完整审查报告输出

# 【P1-2】模型单价（元/千token）：用于诊断面板费用估算展示，请按服务商实际定价修改
LLM_PRICE_PROMPT_PER_1K = float(os.getenv("LLM_PRICE_PROMPT_PER_1K", "0.001"))
LLM_PRICE_COMPLETION_PER_1K = float(os.getenv("LLM_PRICE_COMPLETION_PER_1K", "0.002"))

# ---------- 嵌入模型 ----------
# 【根因4b修复】bge-m3 本地无缓存会导致静默降级为哈希伪向量；改为本地已缓存的
# bge-large-zh-v1.5（1024 维，与 EMBED_DIM 一致）。未安装 sentence-transformers
# 或本地无权重时仍自动降级为哈希伪向量，保证Demo可跑；强制 local_files_only 绝不联网。
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "BAAI/bge-large-zh-v1.5")
EMBED_DIM = int(os.getenv("EMBED_DIM", "1024"))

# ---------- RAG 知识库 ----------
KNOWLEDGE_BASE_DIR = BASE_DIR / "knowledge_base"     # 人工导入的法律txt/docx原始文件
FAISS_INDEX_PATH = BASE_DIR / "data" / "law_faiss.index"
BM25_PATH = BASE_DIR / "data" / "law_bm25.pkl"
CHUNKS_PATH = BASE_DIR / "data" / "law_chunks.json"

HYBRID_TOP_K = int(os.getenv("HYBRID_TOP_K", "12"))  # 混合检索召回条数（【调大】单轮法条给足）
RERANK_TOP_K = int(os.getenv("RERANK_TOP_K", "6"))   # Rerank后保留条数（【调大】减少法条召回缺失）
RERANKER_MODEL = os.getenv("RERANKER_MODEL", "BAAI/bge-reranker-base")  # 本地已缓存，bge-reranker-v2-m3 本地无
# reranker 二次打分阈值：低于该值（logit<0 ≈ 相关概率<50%）的召回直接丢弃，过滤无关法条片段
RERANK_MIN_SCORE = float(os.getenv("RERANK_MIN_SCORE", "0.0"))

# ---------- 知识库管理（管理员后台，与普通业务页面隔离） ----------
# 【P0-续-3 安全加固】知识库管理页管理员口令：从 .env 读取，绝不硬编码；
# 未配置时知识库管理页整体锁定（防止任何人对向量库删除/入库）
KB_ADMIN_PASSWORD = os.getenv("KB_ADMIN_PASSWORD", "")
# ChromaDB 持久化向量库；未安装 chromadb 时自动降级复用原 FAISS/numpy 向量检索路径
CHROMA_DIR = BASE_DIR / "data" / "chroma_db"
CHROMA_COLLECTION = os.getenv("CHROMA_COLLECTION", "law_chunks")
USE_CHROMA = os.getenv("USE_CHROMA", "1") not in {"0", "false", "False"}  # 置0可强制走原FAISS路径
KB_REGISTRY_PATH = BASE_DIR / "data" / "kb_registry.json"   # 入库文档登记表（法律名称/条数/标签/时间）
KB_CHUNKS_PATH = BASE_DIR / "data" / "kb_chunks.json"       # 知识库管理页入库的全部法条块

# ---------- 混合检索权重与日志 ----------
# BM25 关键词检索权重（【调高】关键词匹配优先于向量相似度，降低法条编号/术语召回缺失）
BM25_WEIGHT = float(os.getenv("BM25_WEIGHT", "2.0"))
VEC_WEIGHT = float(os.getenv("VEC_WEIGHT", "1.0"))

# ---- 查询扩展与领域偏置（解决口语提问检索偏题，见 legal_rag/query_expand.py）----
QUERY_EXPAND = os.getenv("QUERY_EXPAND", "1") not in {"0", "false", "False"}  # 置0可完全回退原行为
DOMAIN_BONUS = float(os.getenv("DOMAIN_BONUS", "1.35"))  # 同领域法条在融合分上的乘数
VECTOR_TOP_K = int(os.getenv("VECTOR_TOP_K", "10"))   # 向量单路召回条数
# 检索日志：打印召回 chunk 列表，便于排查"搜不到法条"
RETRIEVAL_LOG = os.getenv("RETRIEVAL_LOG", "1") not in {"0", "false", "False"}
RETRIEVAL_LOG_PATH = BASE_DIR / "data" / "retrieval.log"

# BM25 分词：优先 jieba，未安装时降级为中文 bigram
USE_JIEBA = os.getenv("USE_JIEBA", "1") not in {"0", "false", "False"}

# 相关性门槛：融合得分低于该值视为"不相关"，直接丢弃并返回"未检索到相关法条依据"。
# 防止向量库对任何查询都返回最近邻，把低相关噪声当成RAG证据（Guard只校验是否在证据池，
# 不校验相关性，故必须在检索层拦掉）。
MIN_FUSED_SCORE = float(os.getenv("MIN_FUSED_SCORE", "0.3"))

# 【P1-1】旧版本法条降权系数：status≠"现行有效"的chunk融合得分乘以该系数（0.6≈降权40%），
# 同等内容下优先召回现行有效版本；0<系数<1，设1可关闭降权
LAW_STALE_PENALTY = float(os.getenv("LAW_STALE_PENALTY", "0.6"))

# 【P0-1 联动】Agent域间放行矩阵：key=检索域，value=额外放行的法条chunk域集合。
# 劳动用工合同审查（labor_agent域）同时放行民事类法条（劳动合同纠纷同时适用民法典合同编）；
# 民事域不加放行——普通民事/买卖等合同检索自动过滤劳动类法条chunk。
DOMAIN_EXTRA_ALLOW = {"labor_agent": {"civil_agent"}}

# ---------- 单法条粒度切片约束 ----------
MAX_ARTICLE_CHARS = int(os.getenv("MAX_ARTICLE_CHARS", "2000"))  # 单条法条超长告警阈值（不切碎法条）

# ---------- Guard Agent ----------
# Guard校验最大重试次数：驳回后强制重新检索RAG再生成
GUARD_MAX_RETRIES = int(os.getenv("GUARD_MAX_RETRIES", "2"))
# 后置Guard（独立程序化兜底）最大重试次数：防止无限循环消耗API额度
POST_GUARD_MAX_RETRIES = int(os.getenv("POST_GUARD_MAX_RETRIES", "2"))
# 引用法条与检索证据的最小字符重叠率，低于该值视为疑似编造
GUARD_MIN_EVIDENCE_OVERLAP = 0.35

# ---------- 合同审查流水线（RAG + DeepSeek 专项） ----------
# 过滤后相关法条少于该数量 → 启用补充检索（拓展关键词二次查询知识库）
CONTRACT_MIN_LAWS = int(os.getenv("CONTRACT_MIN_LAWS", "8"))
# 补充检索后有效法条仍少于该数量 → 报告中提示"知识库未找到相关法条，部分内容无法做风险判断"
CONTRACT_LAW_SHORTAGE = int(os.getenv("CONTRACT_LAW_SHORTAGE", "3"))
# 送入大模型的法条上下文总长度预算（字符）：超预算按合同相关度截断，避免塞入大量无关材料诱发幻觉
CONTRACT_LAW_CTX_BUDGET = int(os.getenv("CONTRACT_LAW_CTX_BUDGET", "12000"))
# 法条不足时的固定业务提示（禁止大模型编造，如实告知用户）
LAW_SHORTAGE_NOTICE = "知识库未找到相关法条，部分内容无法做风险判断"
# 【2026-09-12 修复】RAG完全未检索到法条时不再终止审查，改为输出该提示并继续出报告
#（提示语按用户需求原文固定；Guard程序通道将其视为"诚实声明"放行）
PARTIAL_LAW_NOTICE = "部分法条未检索到，部分风险仅供参考"

# ---------- 长合同分段审查 ----------
# 合同超过该字符数 → 按条款边界分段送审（短合同保持原逻辑，一次性全文审查）
CONTRACT_LONG_THRESHOLD = int(os.getenv("CONTRACT_LONG_THRESHOLD", "6000"))
# 单段目标字符数（按条款边界切分，绝不从条款中间截断）
CONTRACT_SEGMENT_CHARS = int(os.getenv("CONTRACT_SEGMENT_CHARS", "4000"))
# 最大分段数（超出直接提示"文档过长"，防止失控消耗API额度）
CONTRACT_MAX_SEGMENTS = int(os.getenv("CONTRACT_MAX_SEGMENTS", "12"))
# token超限/文档过长的固定友好提示
DOC_TOO_LONG_NOTICE = "文档过长，建议拆分后再上传审查"

# ---------- Query改写（检索质量优化，可用开关调试对比） ----------
# 开：审查前先用LLM从合同片段提取法律关键信息，生成2-3条扩展检索query，
#     与基础query一起送混合检索（多一次轻量LLM调用）；关：完全复用旧检索逻辑，零额外调用。
QUERY_REWRITE_ENABLED = os.getenv("QUERY_REWRITE_ENABLED", "1") not in {"0", "false", "False"}
QUERY_REWRITE_MAX = int(os.getenv("QUERY_REWRITE_MAX", "3"))  # 最多生成几条改写query

# ---------- 业务异常处理 ----------
# LLM 超时/限流自动重试次数（首次之外最多重试几次；各环节重试上限均为有限次，杜绝死循环消耗API）
LLM_CALL_MAX_RETRIES = int(os.getenv("LLM_CALL_MAX_RETRIES", "2"))

# ---------- 审查结果缓存（相同合同直接返回缓存报告，不重复调用LLM） ----------
REVIEW_CACHE_ENABLED = os.getenv("REVIEW_CACHE_ENABLED", "1") not in {"0", "false", "False"}
REVIEW_CACHE_TTL_HOURS = int(os.getenv("REVIEW_CACHE_TTL_HOURS", "24"))  # 缓存过期时间（小时）
REVIEW_CACHE_DIR = BASE_DIR / "data" / "review_cache"  # 缓存存放目录（JSON文件，一份合同一个文件）
# 缓存逻辑版本：合同审查链路代码/提示词变更时递增，旧缓存自动失效，防止返回过期口径的结果
# v4: P0-4 输出格式改为JSON Mode（旧文本模板口径的缓存全部失效）
REVIEW_CACHE_VERSION = os.getenv("REVIEW_CACHE_VERSION", "v4")
# 合同审查调试日志（query列表/原始chunk/过滤后法条集合，完整留存便于排查召回异常）
CONTRACT_DEBUG_LOG_PATH = BASE_DIR / "data" / "contract_review.log"
# 风险覆盖度警告阈值：合同超过该字符数而风险仅1条 → 前端展示"可能未完整遍历"警告
CONTRACT_COVERAGE_WARN_CHARS = int(os.getenv("CONTRACT_COVERAGE_WARN_CHARS", "600"))

# ---------- 顶部强制免责提示 ----------
DISCLAIMER = "⚠️ 本原型不能替代执业律师法律意见，不构成正式法律建议。"
