# -*- coding: utf-8 -*-
"""任务分发测试：线程池 / Celery 两条路径与回退逻辑。

不真起 broker、不真跑审查，只验证「任务最终被谁执行」这个决策本身。
真链路（broker → worker → 落库）由 scripts/celery_smoke.py 单独跑。
"""
from __future__ import annotations

import pytest

from app.core.config import settings
from app.services import review_service


@pytest.fixture()
def clean_inflight():
    """用例前后清空在跑集合，避免污染其他用例的 drain_executor。"""
    review_service._inflight.clear()
    yield
    review_service._inflight.clear()


class TestDispatch:
    def test_default_is_thread_pool(self, monkeypatch, clean_inflight):
        monkeypatch.setattr(settings, "CELERY_BROKER_URL", "")
        calls = []
        monkeypatch.setattr(review_service, "run_task_entry", lambda *a: calls.append(a))

        future = review_service.dispatch_task(1, "合同正文", "甲方", "通用审查")

        assert future is not None, "未配置 broker 时必须返回线程池句柄"
        future.result(timeout=5)
        assert calls == [(1, "合同正文", "甲方", "通用审查")]

    def test_broker_config_switches_to_celery(self, monkeypatch, clean_inflight):
        monkeypatch.setattr(settings, "CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
        import app.tasks.review_tasks as rt

        sent = {}
        monkeypatch.setattr(rt.run_review_task, "delay", lambda *a, **k: sent.setdefault("args", a))

        future = review_service.dispatch_task(2, "正文", "乙方", "付款条款")

        assert future is None, "Celery 模式下句柄在 broker，不应返回本地 Future"
        assert sent["args"] == (2, "正文", "乙方", "付款条款")

    def test_broker_down_falls_back_to_thread_pool(self, monkeypatch, clean_inflight):
        """投递失败必须回退，否则任务会永远停在 PENDING。"""
        monkeypatch.setattr(settings, "CELERY_BROKER_URL", "redis://127.0.0.1:6390/0")
        import app.tasks.review_tasks as rt

        def boom(*a, **k):
            raise OSError("broker 不可达")

        monkeypatch.setattr(rt.run_review_task, "delay", boom)
        calls = []
        monkeypatch.setattr(review_service, "run_task_entry", lambda *a: calls.append(a))

        future = review_service.dispatch_task(3, "正文", "甲方", "通用审查")

        assert future is not None
        future.result(timeout=5)
        assert calls == [(3, "正文", "甲方", "通用审查")], "回退后任务应真的被线程执行"


class TestCeleryApp:
    def test_celery_enabled_flag(self, monkeypatch):
        from app.tasks.celery_app import celery_enabled

        monkeypatch.setattr(settings, "CELERY_BROKER_URL", "")
        assert celery_enabled() is False
        monkeypatch.setattr(settings, "CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
        assert celery_enabled() is True

    def test_task_registered(self):
        """任务必须注册进 Celery，否则 worker 收到消息会报 unregistered task。"""
        from app.tasks.celery_app import celery_app
        import app.tasks.review_tasks  # noqa: F401
        import app.tasks.selftest  # noqa: F401

        names = set(celery_app.tasks.keys())
        assert "review.run" in names
        assert "system.ping" in names

    def test_worker_limits_come_from_settings(self):
        from app.tasks.celery_app import celery_app

        assert celery_app.conf.task_time_limit == settings.CELERY_TASK_TIME_LIMIT
        assert celery_app.conf.worker_prefetch_multiplier == 1
        assert celery_app.conf.task_acks_late is True
