# -*- coding: utf-8 -*-
"""全局配置（Pydantic Settings）。

设计原则：
1. **字段名与原 config.py 完全一致**——LLM_API_KEY / BM25_WEIGHT / GUARD_MAX_RETRIES …
   这样原有算法代码（retriever.py / contract_review.py / post_guard.py）不需要任何改动。
2. 新增配置一律有安全默认值，缺省也能把服务起起来。
3. 敏感项（密钥、数据库口令）只从环境变量 / .env 读取，禁止硬编码。

环境变量文件查找顺序：backend/.env  →  项目根/.env
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.paths import BACKEND_ROOT, PROJECT_ROOT

_ENV_FILES = (str(BACKEND_ROOT / ".env"), str(PROJECT_ROOT / ".env"))


class Settings(BaseSettings):
    """全部后端配置。字段名即环境变量名（大小写不敏感）。"""

    model_config = SettingsConfigDict(
        env_file=_ENV_FILES,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ==================== 应用基础 ====================
    APP_NAME: str = "中小企业合同智能审查系统"
    APP_VERSION: str = "1.0.0"
    API_V1_PREFIX: str = "/api/v1"
    DEBUG: bool = True
    # 逗号分隔。开发期给 Vite 默认端口，生产期由 Nginx 同域部署，无需跨域。
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    # ==================== 数据库 ====================
    # 留空则按 DB_* 拼装 MySQL 连接串；显式填写可覆盖（例如测试用 sqlite）。
    DATABASE_URL: str = ""
    DB_HOST: str = "127.0.0.1"
    DB_PORT: int = 3306
    DB_USER: str = "root"
    DB_PASSWORD: str = ""
    DB_NAME: str = "legal_review"
    DB_ECHO: bool = False
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_RECYCLE: int = 1800  # MySQL 默认 wait_timeout 8h，提前回收避免 "MySQL server has gone away"

    # ==================== Redis（可选，缺失自动降级） ====================
    REDIS_URL: str = ""
    REDIS_DB: int = 0
    CACHE_TTL_SECONDS: int = 86400  # 检索结果缓存 24h，与原 REVIEW_CACHE_TTL_HOURS 对齐
    TASK_PROGRESS_TTL: int = 86400

    # ==================== 认证与安全 ====================
    # 生产环境必须通过环境变量注入；下方默认值仅用于本地开发，启动时会打印告警。
    JWT_SECRET: str = "dev-only-change-me-in-production"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 30
    REFRESH_EXPIRE_DAYS: int = 7
    BCRYPT_ROUNDS: int = 12
    # 登录失败锁定：同一用户名连续失败 N 次锁定 M 分钟（防暴力破解）
    LOGIN_FAIL_LIMIT: int = 5
    LOGIN_LOCK_MINUTES: int = 15
    # 注册限流：同一 IP 每小时最多成功注册 N 个账号（防批量灌号）；设为 0 关闭
    REGISTER_LIMIT_PER_HOUR: int = 10
    REGISTER_LIMIT_WINDOW_SEC: int = 3600

    # ==================== 文件存储 ====================
    UPLOAD_DIR: str = str(PROJECT_ROOT / "data" / "_upload")
    EXPORT_DIR: str = str(PROJECT_ROOT / "data" / "_export")
    MAX_UPLOAD_MB: int = 20
    ALLOWED_UPLOAD_EXT: str = ".docx,.pdf,.txt,.md"

    # ==================== LLM（沿用原配置名） ====================
    LLM_PROVIDER: str = "openai_compatible"
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = "https://api.deepseek.com/v1"
    LLM_MODEL: str = "deepseek-v4-flash"
    LLM_TIMEOUT: int = 120
    LLM_TEMPERATURE: float = 0.1
    LLM_TOP_P: float = 0.3
    LLM_MAX_TOKENS: int = 8192
    LLM_PRICE_PROMPT_PER_1K: float = 0.001
    LLM_PRICE_COMPLETION_PER_1K: float = 0.002
    LLM_CALL_MAX_RETRIES: int = 2

    # ==================== 嵌入与检索（沿用原配置名） ====================
    EMBEDDING_MODEL: str = "BAAI/bge-large-zh-v1.5"
    EMBED_DIM: int = 1024
    HYBRID_TOP_K: int = 12
    RERANK_TOP_K: int = 6
    RERANKER_MODEL: str = "BAAI/bge-reranker-base"
    RERANK_MIN_SCORE: float = 0.0
    BM25_WEIGHT: float = 2.0
    VEC_WEIGHT: float = 1.0
    VECTOR_TOP_K: int = 10
    RETRIEVAL_LOG: bool = True
    USE_JIEBA: bool = True
    MIN_FUSED_SCORE: float = 0.3
    LAW_STALE_PENALTY: float = 0.6
    MAX_ARTICLE_CHARS: int = 2000
    USE_CHROMA: bool = True
    CHROMA_COLLECTION: str = "law_chunks"

    # ==================== 防幻觉（沿用原配置名） ====================
    GUARD_MAX_RETRIES: int = 2
    POST_GUARD_MAX_RETRIES: int = 2
    GUARD_MIN_EVIDENCE_OVERLAP: float = 0.35

    # ==================== 合同审查流水线（沿用原配置名） ====================
    CONTRACT_MIN_LAWS: int = 8
    CONTRACT_LAW_SHORTAGE: int = 3
    CONTRACT_LAW_CTX_BUDGET: int = 12000
    CONTRACT_LONG_THRESHOLD: int = 6000
    CONTRACT_SEGMENT_CHARS: int = 4000
    CONTRACT_MAX_SEGMENTS: int = 12
    CONTRACT_COVERAGE_WARN_CHARS: int = 600
    QUERY_REWRITE_ENABLED: bool = True
    QUERY_REWRITE_MAX: int = 3

    # ==================== 审查缓存（沿用原配置名） ====================
    REVIEW_CACHE_ENABLED: bool = True
    REVIEW_CACHE_TTL_HOURS: int = 24
    REVIEW_CACHE_VERSION: str = "v4"

    # ==================== 知识库管理（沿用原配置名） ====================
    KB_ADMIN_PASSWORD: str = ""

    # ==================== 异步任务 ====================
    CELERY_BROKER_URL: str = ""
    CELERY_RESULT_BACKEND: str = ""
    CELERY_TASK_SOFT_TIME_LIMIT: int = 300
    CELERY_TASK_TIME_LIMIT: int = 360
    CELERY_WORKER_CONCURRENCY: int = 2
    # 无 Redis 时退化为进程内线程池执行，保证本机演示可用
    TASK_EXECUTOR: str = "auto"  # auto | celery | thread

    # ==================== 日志 ====================
    LOG_DIR: str = str(PROJECT_ROOT / "logs")
    LOG_LEVEL: str = "INFO"
    LOG_ROTATE_MAX_BYTES: int = 10 * 1024 * 1024
    LOG_ROTATE_BACKUP: int = 5
    SLOW_REQUEST_MS: int = 60000
    # 启动时预热知识库（加载法条切片与 BM25 索引）。生产建议开启，
    # 本地调试若嫌启动慢可置 false，首个请求会自行加载。
    WARMUP_RAG: bool = True

    # ==================== 业务常量 ====================
    DISCLAIMER: str = "本系统输出仅为风险提示，不构成正式法律意见，不能替代执业律师。"
    LAW_SHORTAGE_NOTICE: str = "知识库未找到相关法条，部分内容无法做风险判断"
    PARTIAL_LAW_NOTICE: str = "部分法条未检索到，部分风险仅供参考"
    DOC_TOO_LONG_NOTICE: str = "文档过长，建议拆分后再上传审查"
    DEFAULT_PAGE_SIZE: int = 10
    MAX_PAGE_SIZE: int = 100

    # ---------------- 派生属性 ----------------
    @field_validator("CORS_ORIGINS")
    @classmethod
    def _strip_origins(cls, v: str) -> str:
        return ",".join(x.strip() for x in v.split(",") if x.strip())

    @property
    def cors_origin_list(self) -> List[str]:
        return [x for x in self.CORS_ORIGINS.split(",") if x]

    @property
    def allowed_ext_list(self) -> List[str]:
        return [x.strip().lower() for x in self.ALLOWED_UPLOAD_EXT.split(",") if x.strip()]

    @property
    def database_url(self) -> str:
        """业务库连接串。DATABASE_URL 显式指定时优先。"""
        if self.DATABASE_URL:
            return self.DATABASE_URL
        from urllib.parse import quote_plus

        pwd = quote_plus(self.DB_PASSWORD)
        return (
            f"mysql+pymysql://{self.DB_USER}:{pwd}@{self.DB_HOST}:{self.DB_PORT}"
            f"/{self.DB_NAME}?charset=utf8mb4"
        )

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    def ensure_dirs(self) -> None:
        for d in (
            self.UPLOAD_DIR,
            self.EXPORT_DIR,
            self.LOG_DIR,
            str(PROJECT_ROOT / "data" / "review_history"),
            str(PROJECT_ROOT / "data" / "review_cache"),
        ):
            Path(d).mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
