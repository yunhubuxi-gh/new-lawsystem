# -*- coding: utf-8 -*-
"""查询扩展单元测试（纯函数，不依赖知识库与模型）。

作用：把"口语 → 法言法语"的映射钉死，防止后续调整词典时悄悄回退，
导致检索偏题问题复发（该问题曾使 Hit@6 只有 40%）。
"""
from __future__ import annotations

import sys

from legal_rag.query_expand import detect_domains, domain_bonus, expand_query


class TestExpand:
    def test_colloquial_to_legal_terms(self):
        """口语"没签劳动合同被辞退"必须扩展出法条里的标准表述。"""
        text, _ = expand_query("我在公司干了两年没签劳动合同，现在被辞退了，能要什么赔偿？")
        assert "未订立书面劳动合同" in text
        assert "二倍工资" in text
        assert "经济补偿" in text or "赔偿金" in text

    def test_stopwords_removed(self):
        """有实词的问句里，语气词与提问词必须被剔除。"""
        text, _ = expand_query("请问房东不退押金我该怎么办呢")
        assert "请问" not in text
        assert "怎么办" not in text
        assert "房东" in text and "押金" in text

    def test_pure_chitchat_falls_back(self):
        """整句都是语气词时回退原句，避免检索串为空导致零召回。"""
        text, _ = expand_query("请问我该怎么办呢")
        assert text  # 不为空

    def test_original_words_kept(self):
        """原句关键词不能被扩展吞掉（向量路依赖原始语义）。"""
        text, _ = expand_query("房东不退押金")
        assert "房东" in text and "押金" in text

    def test_domain_labor(self):
        assert "labor" in detect_domains("公司拖欠我三个月工资一直不给")

    def test_domain_multi(self):
        """跨领域提问应同时命中多个领域，不能被单一领域过滤掉。"""
        d = detect_domains("公司没给我缴社保还把我辞退了，租房押金也不退")
        assert "labor" in d and "contract" in d

    def test_domain_short_query(self):
        assert "traffic" in detect_domains("开车被追尾了人受伤")

    def test_no_domain_for_plain_chat(self):
        assert detect_domains("你好") == set()


class TestDomainBonus:
    def test_law_level(self):
        assert domain_bonus("中华人民共和国劳动合同法", "劳动争议", {"labor"}, 1.35) == 1.35

    def test_civil_code_by_chapter(self):
        """民法典按"编"加权：合同编命中，人格权编不命中。"""
        assert domain_bonus("中华人民共和国民法典", "合同编 租赁合同", {"contract"}, 1.35) == 1.35
        assert domain_bonus("中华人民共和国民法典", "人格权编", {"contract"}, 1.35) == 1.0

    def test_no_domain_no_bonus(self):
        assert domain_bonus("中华人民共和国刑法", "总则", set(), 1.35) == 1.0
