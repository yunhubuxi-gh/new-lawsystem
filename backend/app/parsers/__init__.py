# -*- coding: utf-8 -*-
"""文档解析兼容层。原实现位于项目根 ``document_parse/``。"""
from app.core.paths import ensure_project_root_on_path

ensure_project_root_on_path()

from document_parse.parser import parse_document  # noqa: E402

__all__ = ["parse_document"]
