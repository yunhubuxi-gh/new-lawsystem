# -*- coding: utf-8 -*-
"""
单元测试：legal_rag.chunking 单法条粒度切片（纯函数，离线零副作用）
================================================================
覆盖：
- 中文/阿拉伯条号互转（int_to_cn_article / cn_to_int / normalize_article_no）；
- clean_law_text 清洗（页码/目录行/换行/全角空格）；
- split_law_articles 正常、空输入、超长、乱码、无条号输入；
- build_chunks_from_document 统计（条号断档/超长告警/缺失元数据）。
================================================================
"""
import pytest

from legal_rag.chunking import (build_chunks_from_document, clean_law_text,
                                cn_to_int, int_to_cn_article,
                                normalize_article_no, split_law_articles)


# ---------- 条号数字互转 ----------
@pytest.mark.parametrize("n,expected", [
    (1, "一"), (9, "九"), (10, "十"), (13, "十三"), (20, "二十"),
    (23, "二十三"), (99, "九十九"), (100, "一百"), (101, "一百零一"),
    # 业务实现：一百一十输出为"一百十"（cn_to_int 可无损回读，往返一致即可）
    (110, "一百十"), (509, "五百零九"), (999, "九百九十九"),
    (1000, "一千"), (1260, "一千二百六十"),
])
def test_int_to_cn_article(n, expected):
    assert int_to_cn_article(n) == expected


def test_int_to_cn_article_nonpositive_falls_back():
    assert int_to_cn_article(0) == "0"
    assert int_to_cn_article(-3) == "-3"


@pytest.mark.parametrize("n", [1, 9, 10, 13, 20, 23, 99, 100, 101, 110,
                               123, 509, 999, 1000, 1260])
def test_cn_to_int_round_trip(n):
    assert cn_to_int(int_to_cn_article(n)) == n


@pytest.mark.parametrize("raw,expected", [
    ("五百零九", 509), ("509", 509), ("〇", 0), ("", 0), ("abc", 0),
])
def test_cn_to_int_edge_inputs(raw, expected):
    assert cn_to_int(raw) == expected


# ---------- 条号规范化 ----------
@pytest.mark.parametrize("raw,expected", [
    ("第10条", "第十条"),
    ("第一百二十三条", "第一百二十三条"),
    ("第 5 条", "第五条"),
    ("第十〇条", "第十零条"),  # 〇归一为零，不抛异常
])
def test_normalize_article_no(raw, expected):
    assert normalize_article_no(raw) == expected


def test_normalize_article_no_no_number():
    assert normalize_article_no("没有条号的一段话") == ""
    assert normalize_article_no("") == ""


# ---------- 文本清洗 ----------
def test_clean_law_text_empty():
    assert clean_law_text("") == ""
    assert clean_law_text(None) == ""


def test_clean_law_text_strips_noise():
    raw = "第一章 总则\r\n第一条　当事人应当遵循诚信原则。\r\n- 3 -\r\n第 4 页\r\n第一章 总则……3\r\n"
    out = clean_law_text(raw)
    assert "\r" not in out
    assert "- 3 -" not in out and "第 4 页" not in out
    assert "……" not in out
    assert "当事人应当遵循诚信原则。" in out


def test_clean_law_text_inline_articles_split():
    # 正文被压成一行的兜底：>3个条号且换行极少 → 非句末标点/冒号后的条号前补换行
    # （句号/分号/冒号后的条号按设计不拆，避免误切"承担违约责任。第三人是……"这类正文引用）
    raw = "本合同分四部分，第一条甲方义务，第二条乙方义务，第三条争议解决，第四条附则。"
    out = clean_law_text(raw)
    assert "\n第二条" in out and "\n第三条" in out and "\n第四条" in out


# ---------- 切片：正常输入 ----------
SAMPLE_LAW = """第一章 总则
第一条 为了规范合同行为，保护当事人合法权益，制定本测试条文。
第二条 当事人订立合同，应当遵循公平原则。
第二章 违约责任
第十条 当事人可以约定违约金，也可以约定损失赔偿额的计算方法。
"""

def test_split_law_articles_normal():
    chunks = split_law_articles(SAMPLE_LAW, law_name="测试法", category="民商事核心")
    assert [c.article_no for c in chunks] == ["第一条", "第二条", "第十条"]
    # 一条一chunk：正文完整归属本条，不混入下一条
    assert "制定本测试条文" in chunks[0].text
    assert "公平原则" in chunks[1].text and "诚信" not in chunks[1].text
    # 章节归属：第1、2条→第一章，第10条→第二章
    assert chunks[0].chapter.startswith("第一章")
    assert chunks[2].chapter.startswith("第二章")
    # 元数据齐全
    c0 = chunks[0]
    assert c0.chunk_id == "测试法|第一条"
    assert c0.law_name == "测试法"
    assert c0.metadata["agent"] == "civil_agent"
    assert c0.metadata["scenario_tags"] == ["合同审查", "民事纠纷"]
    assert c0.metadata["status"] == "现行有效"
    assert c0.metadata["article_int"] == 1
    # 条文递增
    ints = [c.metadata["article_int"] for c in chunks]
    assert ints == sorted(ints)


def test_split_law_articles_empty_and_whitespace():
    assert split_law_articles("", law_name="测试法") == []
    assert split_law_articles("   \n\n  ", law_name="测试法") == []


def test_split_law_articles_garbage_and_garbled():
    garbage = "！@#￥%……&*（）dfsfd \t\n\uFFFD\uFFFD乱码\u0007\u0008"
    assert split_law_articles(garbage, law_name="测试法") == []


def test_split_law_articles_no_article_numbers():
    # 只有章标题、没有条号 → 不入库（宁可少收，不可错收）
    text = "第一章 总则\n第二章 违约责任\n"
    assert split_law_articles(text, law_name="测试法") == []


def test_split_law_articles_toc_only():
    text = "目录\n第一章 总则……3\n第二章 违约责任……8\n"
    assert split_law_articles(text, law_name="测试法") == []


def test_split_law_articles_too_short_body_dropped():
    # 条文正文不足4字 → 丢弃
    text = "第一条 好\n第二条 当事人应当遵循诚信原则，合理行使权利履行义务。\n"
    chunks = split_law_articles(text, law_name="测试法")
    assert [c.article_no for c in chunks] == ["第二条"]


def test_split_law_articles_unknown_category_defaults_empty_agent():
    chunks = split_law_articles(SAMPLE_LAW, law_name="测试法", category="不存在的类别")
    assert chunks[0].metadata["agent"] == ""
    assert chunks[0].metadata["category"] == "不存在的类别"


# ---------- build_chunks_from_document：统计与自检 ----------
def test_build_chunks_stats_basic():
    chunks, stats = build_chunks_from_document(SAMPLE_LAW, law_name="测试法",
                                               category="民商事核心")
    assert stats["law_name"] == "测试法"
    assert stats["chunk_count"] == 3
    assert stats["first_article"] == "第一条"
    assert stats["last_article"] == "第十条"
    assert stats["chapters"] == 2
    assert stats["missing_metadata"] == []


def test_build_chunks_stats_gap_detection():
    # 第一条、第二条之后直接第十条 → 断档提示记录断档后的条号（第十条）
    _, stats = build_chunks_from_document(SAMPLE_LAW, law_name="测试法",
                                          category="民商事核心")
    assert "第十条" in stats["gap_articles"]
    assert "第一条" not in stats["gap_articles"]


def test_build_chunks_stats_oversize(monkeypatch):
    import config
    long_body = "当事人应当遵循诚信原则。" * 100  # 远超阈值
    text = f"第一条 {long_body}\n"
    monkeypatch.setattr(config, "MAX_ARTICLE_CHARS", 50)
    chunks, stats = build_chunks_from_document(text, law_name="测试法")
    # 超长法条只告警不切碎：仍是一个chunk
    assert len(chunks) == 1
    assert stats["oversize_articles"] == ["第一条"]


def test_build_chunks_missing_metadata_flagged():
    # 类别为空 → 元数据缺失被自检标记
    _, stats = build_chunks_from_document(SAMPLE_LAW, law_name="测试法", category="")
    assert stats["missing_metadata"]
