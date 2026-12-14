# -*- coding: utf-8 -*-
"""法条引用解析测试，重点覆盖「按法条原文反查」这条兜底通路。

背景：真实审查中模型常只回传条文正文，不写法律名与条号，导致
biz_review_evidence 一行都落不进去，法条可溯源率归零。
"""
from __future__ import annotations

import pytest

from app.models.kb import KbArticle, KbLaw
from app.services.article_resolver import ArticleResolver, _fragment


@pytest.fixture()
def kb(db):
    # 测试库在同一进程内复用，先清空避免 law_name 唯一约束冲突
    db.query(KbArticle).delete()
    db.query(KbLaw).delete()
    db.commit()

    law = KbLaw(law_name="中华人民共和国民法典", short_name="民法典", status="现行有效", article_count=2)
    db.add(law)
    db.flush()
    db.add_all([
        KbArticle(
            law_id=law.id,
            article_no="第六百八十条",
            article_index=680,
            chapter="第十二章 借款合同",
            content="禁止高利放贷，借款的利率不得违反国家有关规定。\n借款合同对支付利息没有约定的，视为没有利息。",
            char_count=50,
            status="现行有效",
        ),
        KbArticle(
            law_id=law.id,
            article_no="第五百八十五条",
            article_index=585,
            chapter="第八章 违约责任",
            content="当事人可以约定一方违约时应当根据违约情况向对方支付一定数额的违约金。",
            char_count=40,
            status="现行有效",
        ),
    ])
    db.commit()
    return law


def test_fragment_strips_blank_and_article_prefix():
    assert _fragment("  第六百八十条 禁止高利放贷 \n借款", 10) == "禁止高利放贷借款"
    assert _fragment("", 10) == ""


def test_resolve_by_text_hit_across_newline(db, kb):
    """库内正文含换行，模型回传的文本没有换行，仍应命中。"""
    resolver = ArticleResolver(db)
    text = "禁止高利放贷，借款的利率不得违反国家有关规定。借款合同对支付利息没有约定的，视为没有利息。"
    assert resolver.resolve_by_text(text) is not None


def test_resolve_by_text_ignores_leading_article_no(db, kb):
    resolver = ArticleResolver(db)
    text = "第五百八十五条 当事人可以约定一方违约时应当根据违约情况向对方支付一定数额的违约金。"
    assert resolver.resolve_by_text(text) is not None


def test_resolve_by_text_returns_none_for_unknown(db, kb):
    resolver = ArticleResolver(db)
    assert resolver.resolve_by_text("这是一段知识库里根本不存在的法律条文内容，用于验证不会误命中。") is None


def test_resolve_by_text_rejects_short_text(db, kb):
    resolver = ArticleResolver(db)
    assert resolver.resolve_by_text("禁止高利") is None
    assert resolver.resolve_by_text("") is None


def test_resolve_by_text_cached(db, kb):
    """同一段文本重复查询走缓存，不重复打库。"""
    resolver = ArticleResolver(db)
    text = "当事人可以约定一方违约时应当根据违约情况向对方支付一定数额的违约金。"
    first = resolver.resolve_by_text(text)
    second = resolver.resolve_by_text(text)
    assert first == second and first is not None
    assert any(v for v in resolver._text_cache.values())


def test_resolve_by_law_and_no_still_works(db, kb):
    """原有精确解析不能被新通路影响。"""
    resolver = ArticleResolver(db)
    assert resolver.resolve("民法典", "第六百八十条") is not None
    assert resolver.resolve("中华人民共和国民法典", "第680条") is not None
    assert resolver.resolve("民法典", "第九百九十九条") is None
