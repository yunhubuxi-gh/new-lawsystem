# -*- coding: utf-8 -*-
"""上传文件落盘与安全校验。

安全要点：
- 扩展名白名单 + 大小上限，防止上传可执行文件或超大文件打满磁盘；
- 文件名不直接使用用户输入，统一转 UUID，避免路径穿越（../../etc/passwd）；
- 按 用户 id / 日期 分目录，便于清理与备份。
"""
from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path

from fastapi import UploadFile

from app.core.config import settings
from app.core.exceptions import BusinessRuleError
from app.core.logging import get_logger

logger = get_logger(__name__)


def user_upload_dir(user_id: int) -> Path:
    path = Path(settings.UPLOAD_DIR) / str(user_id) / date.today().strftime("%Y%m%d")
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_upload(file: UploadFile, user_id: int) -> Path:
    """保存上传文件并返回本地路径。"""
    filename = file.filename or "未命名.txt"
    suffix = Path(filename).suffix.lower()
    if suffix not in settings.allowed_ext_list:
        raise BusinessRuleError(
            f"不支持的文件类型 {suffix or '(无扩展名)'}，仅支持 {', '.join(settings.allowed_ext_list)}"
        )

    data = file.file.read()
    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
    if len(data) > max_bytes:
        raise BusinessRuleError(f"文件超过 {settings.MAX_UPLOAD_MB}MB 上限，请压缩后重试")
    if not data:
        raise BusinessRuleError("上传文件为空")

    target = user_upload_dir(user_id) / f"{uuid.uuid4().hex}{suffix}"
    target.write_bytes(data)
    logger.info("上传文件已保存 user=%s name=%s size=%s", user_id, filename, len(data))
    return target


def cleanup(path: Path | None) -> None:
    if path is None:
        return
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        logger.warning("临时文件清理失败：%s", path)
