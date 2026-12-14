# -*- coding: utf-8 -*-
"""向量缓存签名交叉校验（A3）。

只测 LegalRAG._vector_cache_sig_ok() 的四种边界情况，
不触碰真实 data/ 目录，不加载嵌入模型。
"""
from __future__ import annotations

import json

import pytest

import config as rag_config
from legal_rag.retriever import LegalRAG


class _FakeEmbedder:
    backend = "unit-test-backend"


def _make_rag(tmp_path, monkeypatch):
    """绕过 __init__ 造一个只有 embedder 的实例，并把数据目录指向临时路径。"""
    monkeypatch.setattr(rag_config, "BASE_DIR", tmp_path)
    (tmp_path / "data").mkdir(exist_ok=True)
    rag = object.__new__(LegalRAG)
    rag.embedder = _FakeEmbedder()
    return rag


def _current_sig():
    return (
        f"{rag_config.EMBEDDING_MODEL}|{rag_config.EMBED_DIM}|"
        f"{_FakeEmbedder.backend}"
    )


def test_sig_ok_when_meta_matches(tmp_path, monkeypatch):
    rag = _make_rag(tmp_path, monkeypatch)
    (tmp_path / "data" / "law_vector_cache.meta.json").write_text(
        json.dumps({"sig": _current_sig(), "keys": []}), encoding="utf-8"
    )
    assert rag._vector_cache_sig_ok() is True


def test_sig_bad_when_model_changed(tmp_path, monkeypatch):
    rag = _make_rag(tmp_path, monkeypatch)
    (tmp_path / "data" / "law_vector_cache.meta.json").write_text(
        json.dumps({"sig": "OLD-MODEL|1024|hash", "keys": []}), encoding="utf-8"
    )
    assert rag._vector_cache_sig_ok() is False


def test_sig_bad_when_meta_missing(tmp_path, monkeypatch):
    rag = _make_rag(tmp_path, monkeypatch)
    # 不创建 meta 文件
    assert rag._vector_cache_sig_ok() is False


def test_sig_bad_when_json_corrupted(tmp_path, monkeypatch):
    rag = _make_rag(tmp_path, monkeypatch)
    (tmp_path / "data" / "law_vector_cache.meta.json").write_text(
        "{ this is not json", encoding="utf-8"
    )
    assert rag._vector_cache_sig_ok() is False
