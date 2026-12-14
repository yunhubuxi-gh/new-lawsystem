# -*- coding: utf-8 -*-
"""法条引用解析：把「法律名称 + 条号」映射回 kb_article.id。

为什么需要它：向量库的 metadata 只保留 article_id / law_id / status（见实施方案 3.1 节），
而 Guard 输出的是「《民法典》第五百八十五条」这样的文本引用。
落库 biz_review_evidence 时必须换回关系库主键，否则 E-R 图上那条 m:n 关系就是断的。

匹配策略（由严到宽，命中即停）：
1. 法律全称 + 条号精确匹配；
2. 法律简称/去掉书名号后匹配；
3. 只按条号匹配，且该条号在库中唯一（用于模型只写「第五百八十五条」的场景）；
4. 按法条原文反查（模型只回传条文正文、未给法律名与条号的场景）。

第 4 条是实测补上的：模型输出的证据常常只有 org_text 正文，没有 law_name/article_no，
按前三条解析会全部落空，证据表一行都写不进去，法条可溯源率直接归零。
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.kb import KbArticle, KbLaw

logger = get_logger(__name__)

_BOOK_TITLE = re.compile(r"[《》〈〉\"'“”]")


def normalize_law_name(name: str) -> str:
    """去掉书名号、空白，统一用于比对。"""
    if not name:
        return ""
    return _BOOK_TITLE.sub("", name).strip()


def normalize_article_no(no: str) -> str:
    """条号归一化：去空格、去方括号内的条文主旨、统一「第X条」写法。"""
    if not no:
        return ""
    text = _BOOK_TITLE.sub("", str(no)).strip()
    text = re.sub(r"【[^】]*】", "", text)  # 去掉【条文主旨】
    text = re.sub(r"\s+", "", text)
    # 「第585条」-> 「第五百八十五条」交由 chunking.cn_to_int/int_to_cn_article 处理，
    # 这里只在明显是阿拉伯数字时保留原样，由下方按 article_index 兜底匹配。
    return text


_BLANK = re.compile(r"[\s\u3000]+")


def _fragment(text: str, length: int) -> str:
    """取用于 LIKE 比对的连续片段：去掉全部空白与换行，截前 length 个字符。"""
    if not text:
        return ""
    cleaned = _BLANK.sub("", str(text))
    cleaned = re.sub(r"^第[一二三四五六七八九十百千零〇两0-9]{1,6}条", "", cleaned)
    return cleaned[:length]


class ArticleResolver:
    """带本地缓存的法条解析器（一次审查内复用，避免 N+1 查询）。"""

    def __init__(self, db: Session):
        self.db = db
        self._law_cache: Optional[Dict[str, KbLaw]] = None
        self._article_cache: Dict[Tuple[int, str], int] = {}
        self._article_by_index: Dict[Tuple[int, int], int] = {}
        self._text_cache: Dict[str, int] = {}

    def _load_laws(self) -> Dict[str, KbLaw]:
        if self._law_cache is None:
            laws = self.db.execute(select(KbLaw).where(KbLaw.deleted_at.is_(None))).scalars().all()
            cache: Dict[str, KbLaw] = {}
            for law in laws:
                cache[normalize_law_name(law.law_name)] = law
                if law.short_name:
                    cache.setdefault(normalize_law_name(law.short_name), law)
            self._law_cache = cache
        return self._law_cache

    def resolve(self, law_name: str, article_no: str) -> Optional[int]:
        """返回 kb_article.id；解析不到返回 None（调用方应跳过该条证据而非报错）。"""
        law_key = normalize_law_name(law_name)
        no_key = normalize_article_no(article_no)
        if not no_key:
            return None

        law = self._load_laws().get(law_key)
        if law is not None:
            cache_key = (law.id, no_key)
            if cache_key in self._article_cache:
                return self._article_cache[cache_key] or None
            article_id = self.db.execute(
                select(KbArticle.id).where(KbArticle.law_id == law.id, KbArticle.article_no == no_key)
            ).scalar_one_or_none()

            if article_id is None:
                # 兜底：按 article_index 匹配（条号写法差异，如「第五百八十五条」vs「第585条」）
                idx = _article_no_to_index(no_key)
                if idx is not None:
                    article_id = self.db.execute(
                        select(KbArticle.id).where(
                            KbArticle.law_id == law.id, KbArticle.article_index == idx
                        )
                    ).scalars().first()
            self._article_cache[cache_key] = int(article_id) if article_id else 0
            return int(article_id) if article_id else None

        # 没匹配到法律名：退化为按条号全局唯一匹配
        idx = _article_no_to_index(no_key)
        if idx is not None:
            key = (0, idx)
            if key in self._article_by_index:
                return self._article_by_index[key] or None
            ids = self.db.execute(select(KbArticle.id).where(KbArticle.article_index == idx)).scalars().all()
            value = int(ids[0]) if len(ids) == 1 else 0
            self._article_by_index[key] = value
            return value or None

        logger.debug("法条解析失败：law=%s article=%s", law_name, article_no)
        return None

    def resolve_by_text(self, text: str) -> Optional[int]:
        """按法条原文反查 kb_article.id，用于模型只回传条文、未给法律名与条号的场景。

        比对前把库内正文与片段都去掉空白换行，避免多款条文里的换行导致 LIKE 落空。
        片段由长到短重试：长片段唯一命中即可定案；短片段命中多条则视为无解（宁缺勿错）。
        """
        if not text or len(_fragment(text, 80)) < 10:
            return None
        cache_key = _fragment(text, 80)
        if cache_key in self._text_cache:
            return self._text_cache[cache_key] or None

        clean_col = KbArticle.content
        for blank in ("\n", "\r", " ", "\u3000", "\t"):
            clean_col = func.replace(clean_col, blank, "")

        article_id: Optional[int] = None
        for length in (40, 24, 16):
            frag = _fragment(text, length)
            if len(frag) < 10:
                continue
            ids = self.db.execute(
                select(KbArticle.id)
                .where(clean_col.like(f"%{frag}%"))
                .limit(5)
            ).scalars().all()
            if len(ids) == 1:
                article_id = int(ids[0])
                break
            if not ids:
                continue
            # 多条命中：片段仍不够特异，换更长的片段再试（仅当当前不是最长的一段）
            continue

        self._text_cache[cache_key] = article_id or 0
        if article_id is None:
            logger.debug("法条原文反查失败：%s", cache_key[:30])
        return article_id

    def resolve_many(self, pairs: Iterable[Tuple[str, str]]) -> Dict[Tuple[str, str], Optional[int]]:
        result: Dict[Tuple[str, str], Optional[int]] = {}
        for law_name, article_no in pairs:
            result[(law_name, article_no)] = self.resolve(law_name, article_no)
        return result


def _article_no_to_index(no_key: str) -> Optional[int]:
    """把「第四百九十六条」或「第496条」转成整数 496。"""
    from app.rag import cn_to_int

    if not no_key:
        return None
    match = re.match(r"^第(.+?)条", no_key)
    token = match.group(1) if match else no_key
    digits = re.sub(r"\D", "", token)
    if digits and not re.search(r"[一二三四五六七八九十百千零〇两]", token):
        try:
            return int(digits)
        except ValueError:
            return None
    try:
        value = cn_to_int(token)
        return int(value) if value else None
    except Exception:  # noqa: BLE001
        return None
