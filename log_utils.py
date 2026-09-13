# -*- coding: utf-8 -*-
"""
统一日志落盘工具：带大小轮换的追加写，防止日志无限增长占满磁盘。
================================================================
适用各业务模块的文本日志（contract_review.log / retrieval.log / guard_check.log /
business_errors.log / perf_diagnosis.log）。
- 单文件超过 max_bytes 自动轮换为 <名>.1 → <名>.2 …（丢弃最旧，共 backups 个历史）；
- 轮换/写入任何异常都不抛出：日志失败绝不影响业务主流程。
"""
from pathlib import Path

DEFAULT_MAX_BYTES = 5 * 1024 * 1024  # 单文件 5MB
DEFAULT_BACKUPS = 3                  # 最多保留 3 个历史文件


def append_line(path, line: str,
                max_bytes: int = DEFAULT_MAX_BYTES, backups: int = DEFAULT_BACKUPS) -> None:
    """追加一行日志；超限时按序轮换历史文件（os.replace 原子覆盖）"""
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.stat().st_size > max_bytes:
            for i in range(backups - 1, 0, -1):
                src = Path(f"{p}.{i}")
                if src.exists():
                    src.replace(Path(f"{p}.{i + 1}"))
            p.replace(Path(f"{p}.1"))
        with p.open("a", encoding="utf-8") as f:
            f.write(line.rstrip() + "\n")
    except Exception:
        pass
