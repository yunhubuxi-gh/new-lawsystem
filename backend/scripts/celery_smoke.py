# -*- coding: utf-8 -*-
"""Celery 通路自检：broker 投递 → 独立 worker 执行 → 结果回传。

为什么单独写一个脚本：单元测试只能证明"分发决策"对了，
证明不了 worker 真的能起、任务真的被另一个进程执行。这个脚本补的就是这一段。

用法（两个终端）：

    # 终端 1：起 worker（示例用 SQLite 作 broker，无需 Redis）
    set CELERY_BROKER_URL=sqla+sqlite:///./celery_smoke.db
    set CELERY_RESULT_BACKEND=db+sqlite:///./celery_smoke_result.db
    celery -A app.tasks.celery_app.celery_app worker --pool=solo -l info

    # 终端 2：发任务并校验
    python scripts/celery_smoke.py

有 Redis 时把 broker 换成 redis://127.0.0.1:6379/9 即可，脚本无需改动。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import settings  # noqa: E402
from app.tasks.celery_app import celery_app  # noqa: E402
from app.tasks.selftest import ping, whoami  # noqa: E402


def main() -> int:
    if not settings.CELERY_BROKER_URL:
        print("[x] 未配置 CELERY_BROKER_URL，先按脚本头部的说明设置 broker")
        return 1

    print(f"broker   = {settings.CELERY_BROKER_URL}")
    print(f"backend  = {settings.CELERY_RESULT_BACKEND or '(不存结果)'}")
    print(f"当前进程 = {os.getpid()}")
    print("-" * 60)

    try:
        value = ping.delay(41).get(timeout=15)
    except Exception as e:  # noqa: BLE001
        print(f"[x] 没有收到 worker 响应：{type(e).__name__}: {e}")
        print("    → 检查 worker 是否已启动、broker 地址是否一致、队列名是否相同")
        return 2
    if value != 42:
        print(f"[x] ping 返回 {value}，期望 42")
        return 2
    print("[1/2] ping 通过：消息投递到 worker 并成功回传")

    info = whoami.delay().get(timeout=15)
    print(f"[2/2] whoami: pid={info['pid']} host={info['hostname']}")
    if info["pid"] == os.getpid():
        print("[!] 警告：任务居然在调用方进程里执行，说明没有真正用到 worker")
        return 3
    print("-" * 60)
    print("结论：任务由独立进程执行，Celery 链路可用")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
