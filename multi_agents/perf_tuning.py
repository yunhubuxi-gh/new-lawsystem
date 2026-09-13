# -*- coding: utf-8 -*-
"""
优化方案选择开关（用户在前端手动选择启用哪套性能优化方案）
================================================================
- 选择结果持久化到 data/perf_tuning.json，对【后续】的审查请求生效；
- plan_id="default" 表示原始完整默认模式：所有优化开关关闭，业务代码走原有逻辑分支；
- 各优化能力在业务代码中均为"开关开启才生效"的独立分支，原始完整逻辑代码全部保留；
- 读取带 mtime 缓存：多进程（uvicorn后端 / streamlit前端）共享同一份选择文件。
"""
import json
import time
from typing import List, Optional

import config

_PATH = config.BASE_DIR / "data" / "perf_tuning.json"
_mtime_cache = {"mtime": None, "plan": None}

# 全部合法的优化开关key（与 performance.generate_plans 生成的 keys 对应；
# 每个key的业务实现位置见改造说明文档）
VALID_KEYS = {"rag_parallel", "skip_query_rewrite", "disable_reranker", "parallel_segments"}

# 【业务优化】默认启用等价性已实测验证的两项并行优化（2026-09-13）：
# - rag_parallel：多query并发检索（结果合并逻辑与串行完全一致，query向量已批量预取）；
# - parallel_segments：长合同分段并行送审（结果按原文段顺序合并，报告与串行一致）。
# 短合同自测 8/8、长合同分段合并、Guard 校验全部通过后设为默认；切回 plan_id="default"
# 即恢复原始串行完整模式（前端优化方案面板 / POST /api/perf/plan 可随时切换）。
DEFAULT_PLAN = {"plan_id": "combo_perf",
                "title": "默认优化模式（并行检索 + 长合同并行分段，结果与串行一致）",
                "keys": ["rag_parallel", "parallel_segments"]}


def _read() -> dict:
    """读取当前选择（带mtime缓存，文件被其它进程更新后自动感知）"""
    try:
        if not _PATH.exists():
            return dict(DEFAULT_PLAN)
        mtime = _PATH.stat().st_mtime
        if _mtime_cache["mtime"] != mtime or _mtime_cache["plan"] is None:
            _mtime_cache["plan"] = json.loads(_PATH.read_text(encoding="utf-8"))
            _mtime_cache["mtime"] = mtime
        return _mtime_cache["plan"]
    except Exception:
        return dict(DEFAULT_PLAN)


def active_plan() -> dict:
    """当前生效的优化方案 {plan_id, title, keys}"""
    return _read()


def is_enabled(key: str) -> bool:
    """某优化开关是否被当前选中的方案启用"""
    plan = _read()
    if plan.get("plan_id") == "default":
        return False
    return key in (plan.get("keys") or [])


def set_plan(plan_id: str, title: str = "", keys: Optional[List[str]] = None) -> dict:
    """保存用户选择的方案（前端调用）。plan_id="default" 即切回原始完整默认模式。"""
    if plan_id != "default":
        keys = [k for k in (keys or []) if k in VALID_KEYS]
        if not title:
            title = f"自定义优化方案 {plan_id}"
    else:
        keys, title = [], DEFAULT_PLAN["title"]
    plan = {"plan_id": plan_id, "title": title, "keys": keys, "ts": time.time()}
    try:
        _PATH.parent.mkdir(parents=True, exist_ok=True)
        _PATH.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        _mtime_cache["mtime"] = None  # 强制下次重读
    except Exception as e:
        plan["persist_error"] = str(e)
    return plan
