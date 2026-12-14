# -*- coding: utf-8 -*-
"""审查流水线进度钩子。

问题：原有 RouterAgent.dispatch 是一次阻塞调用，内部虽有 performance.step 埋点，
但没有对外暴露"当前进行到哪一步"。改造要求前端进度条反映真实阶段。

做法：**不修改原文件**，在新服务层对 Profiler.record 做一次运行期包装——
每完成一个埋点环节就回调一次。这样进度条读到的是流水线真实阶段名
（如"混合检索""逐条判定""Guard校验"），而不是写死的假百分比。
"""
from __future__ import annotations

import threading
from contextvars import ContextVar
from typing import Callable, Optional

from app.core.logging import get_logger
from app.core.paths import ensure_project_root_on_path

ensure_project_root_on_path()

logger = get_logger(__name__)

# 当前任务的上报回调；由任务执行线程设置，同一线程内的埋点即可读到
_progress_cb: ContextVar[Optional[Callable[[str, int], None]]] = ContextVar("review_progress_cb", default=None)

_patch_lock = threading.Lock()


def set_progress_callback(cb: Optional[Callable[[str, int], None]]) -> None:
    _progress_cb.set(cb)


def install_progress_hook() -> bool:
    """安装一次全局钩子（幂等）。返回是否本次新安装。"""
    with _patch_lock:
        from multi_agents import performance as perf_mod

        profiler_cls = perf_mod.Profiler
        if getattr(profiler_cls, "_legal_progress_patched", False):
            return False

        original_record = profiler_cls.record

        def record(self, name, dur, kind="other", meta=None):  # noqa: ANN001
            original_record(self, name, dur, kind, meta)
            cb = _progress_cb.get()
            if cb is not None:
                try:
                    cb(name, len(self.steps))
                except Exception:  # noqa: BLE001 - 进度上报失败绝不影响主流程
                    logger.debug("进度上报异常（已忽略）", exc_info=True)

        profiler_cls.record = record
        profiler_cls._legal_progress_patched = True  # type: ignore[attr-defined]
        logger.info("审查流水线进度钩子已安装")
        return True
