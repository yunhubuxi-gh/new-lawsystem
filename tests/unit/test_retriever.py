# -*- coding: utf-8 -*-
"""
单元测试：legal_rag.retriever 检索核心（纯逻辑，离线零副作用）
================================================================
不加载真实知识库/嵌入模型/Chroma/Reranker，全部用注入的最小属性驱动：
- _norm 归一化、_tokenize 分词（jieba/bigram）；
- _search_bm25 关键词检索排序 + agent域过滤；
- _fuse 加权融合：关键词命中奖励 / MIN_FUSED_SCORE 相关性门槛 /
  条号精确匹配置顶 / 废止法条降权；
- _merge RRF 兼容路径；
- search() 空知识库 → empty_reason，绝不返回编造内容；
- kb_write_lock 写锁：抢占/冲突拒绝/过期锁回收（全部在临时目录，不碰 data/）。
================================================================
"""
import os
import time as _time

import pytest

import config
from legal_rag.retriever import LegalRAG, KBUpdateInProgressError, kb_write_lock

from conftest import make_bare_rag, make_chunk

LAW = "中华人民共和国测试法"


def _chunks_for_bm25():
    return [
        make_chunk(LAW, "第一条", "租赁合同是出租人将租赁物交付承租人使用、收益的合同。"),
        make_chunk(LAW, "第二条", "当事人可以约定违约金，也可以约定损失赔偿额的计算方法。"),
        make_chunk(LAW, "第三条", "押金应当在租赁关系结束并结清费用后返还承租人。"),
    ]


# ---------- _norm ----------
def test_norm_empty():
    assert LegalRAG._norm({}) == {}


def test_norm_single_is_one():
    assert LegalRAG._norm({3: 7.7}) == {3: 1.0}


def test_norm_min_max():
    out = LegalRAG._norm({0: 1.0, 1: 2.0, 2: 3.0})
    assert out[0] == 0.0 and out[2] == 1.0 and 0 < out[1] < 1


def test_norm_all_equal_is_one():
    out = LegalRAG._norm({0: 5.0, 1: 5.0})
    assert out == {0: 1.0, 1: 1.0}


# ---------- _tokenize ----------
def test_tokenize_jieba_returns_tokens():
    rag = make_bare_rag()
    toks = rag._tokenize("租赁合同押金返还")
    assert toks and all(t.strip() for t in toks)


def test_tokenize_empty_string():
    rag = make_bare_rag()
    assert rag._tokenize("") == []


# ---------- _search_bm25 ----------
def test_search_bm25_ranks_keyword_match_first():
    chunks = _chunks_for_bm25()
    rag = make_bare_rag(chunks)
    try:
        from rank_bm25 import BM25Okapi
        rag._bm25 = BM25Okapi([rag._tokenize(t) for t in rag._texts])
    except Exception:
        pytest.skip("rank_bm25 未安装")
    idx, scores = rag._search_bm25("押金返还", top_k=3)
    assert idx[0] == 2  # 押金条排第一
    assert len(idx) == 3


def test_search_bm25_domain_filter():
    chunks = _chunks_for_bm25()
    # 第三条标记为劳动域 → 民事域检索时被过滤
    chunks[2].metadata["agent"] = "labor_agent"
    rag = make_bare_rag(chunks)
    try:
        from rank_bm25 import BM25Okapi
        rag._bm25 = BM25Okapi([rag._tokenize(t) for t in rag._texts])
    except Exception:
        pytest.skip("rank_bm25 未安装")
    allow = {i for i, c in enumerate(chunks)
             if c.metadata["agent"] in ("civil_agent", "router", "")}
    idx, _ = rag._search_bm25("押金返还", top_k=3, allow=allow)
    assert 2 not in idx
    assert set(idx) <= allow


def test_search_bm25_fallback_wordcount_without_bm25():
    # _bm25=None（未装 rank_bm25）→ 词频粗打分降级，仍能命中关键词条目
    chunks = _chunks_for_bm25()
    rag = make_bare_rag(chunks)
    rag._bm25 = None
    idx, scores = rag._search_bm25("押金", top_k=3)
    assert idx[0] == 2 and scores[idx[0]] > 0


# ---------- _fuse 加权融合 ----------
def test_fuse_keyword_hit_beats_plain_recalls():
    chunks = _chunks_for_bm25()
    rag = make_bare_rag(chunks, backend="hash")
    full = [1.0, 1.0, 1.0]
    # 两条 bm25 分数相同；只有第三条（押金条）与查询词字面命中
    fused = rag._fuse("押金 返还", ([0, 1, 2], full), ([], []), top_k=10)
    assert fused, "至少应保留关键词命中条目"
    assert fused[0][0] == 2


def test_fuse_relevance_gate_drops_noise():
    chunks = _chunks_for_bm25()
    rag = make_bare_rag(chunks, backend="hash")  # 嵌入降级 → 纯噪声命中必须拦掉
    full = [1.0, 0.0, 0.0]
    # 三条都在召回池（idx_bm），第1条既无bm25分也无字面命中 → 融合门槛丢弃
    fused = rag._fuse("押金 返还", ([0, 1, 2], full), ([], []), top_k=10)
    got = {i for i, _ in fused}
    assert got == {0, 2}


def test_fuse_only_considers_recalled_items():
    # 未被任一路召回的条目不参与融合（融合只发生在召回池内）
    chunks = _chunks_for_bm25()
    rag = make_bare_rag(chunks, backend="hash")
    full = [1.0, 0.0, 0.0]
    fused = rag._fuse("押金 返还", ([0], full), ([], []), top_k=10)
    assert [i for i, _ in fused] == [0]


def test_fuse_article_no_exact_match_tops():
    chunks = _chunks_for_bm25()
    rag = make_bare_rag(chunks, backend="real")
    full = [0.5, 1.0, 0.5]
    fused = rag._fuse("测试法第二条怎么规定", ([0, 1, 2], full), ([], []), top_k=10)
    # 查询点名"第二条" → 条号精确匹配置顶（索引文本含条号，字面也命中）
    assert fused[0][0] == 1


def test_fuse_stale_law_downweighted():
    old = make_chunk(LAW, "第一条", "当事人可以约定违约金。", status="已废止")
    new = make_chunk(LAW, "第一条", "当事人可以约定违约金。", status="现行有效")
    chunks = [old, new]
    rag = make_bare_rag(chunks, backend="real")
    full = [1.0, 1.0]
    fused = rag._fuse("违约金", ([0, 1], full), ([], []), top_k=10)
    scores = {i: s for i, s in fused}
    assert scores[1] > scores[0]  # 现行有效版得分更高


def test_fuse_respects_top_k():
    chunks = _chunks_for_bm25()
    rag = make_bare_rag(chunks, backend="real")
    full = [1.0, 1.0, 1.0]
    fused = rag._fuse("押金违约金租赁", ([0, 1, 2], full), ([], []), top_k=2)
    assert len(fused) <= 2


def test_merge_rrf_compat_path():
    chunks = _chunks_for_bm25()
    rag = make_bare_rag(chunks)
    merged = LegalRAG._merge(([0, 1], [1.0, 0.5]), ([1, 2], [0.9, 0.8]), top_k=3)
    idxs = [i for i, _ in merged]
    # 两路共识的条目（1）应排第一
    assert idxs[0] == 1


# ---------- search()：空知识库行为 ----------
def test_search_empty_kb_returns_empty_reason():
    rag = make_bare_rag([])
    result = rag.search("任何查询")
    assert result.evidences == []
    assert result.empty_reason
    assert "知识库" in result.empty_reason


# ---------- kb_write_lock 写锁（临时目录，不碰真实 data/） ----------
def test_kb_write_lock_acquire_and_release(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    lock = tmp_path / "data" / "kb_write.lock"
    with kb_write_lock():
        assert lock.exists()
    assert not lock.exists()


def test_kb_write_lock_conflict_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    lock = tmp_path / "data" / "kb_write.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("9999", encoding="utf-8")  # 模拟他人持锁
    with pytest.raises(KBUpdateInProgressError):
        with kb_write_lock(wait_timeout=0):
            pass


def test_kb_write_lock_stale_lock_recovered(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    lock = tmp_path / "data" / "kb_write.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("9999", encoding="utf-8")
    old = _time.time() - 7200  # 2小时前 → 超过 stale_seconds，视为崩溃残留
    os.utime(str(lock), (old, old))
    with kb_write_lock(wait_timeout=0, stale_seconds=1800):
        assert lock.exists()  # 已回收并重新抢占
    assert not lock.exists()
