# -*- coding: utf-8 -*-
"""
【新增】严格"单法条粒度"切片模块
================================================================
任务要求（硬性）：
- 严格按单法条粒度切片，禁止大段整章切割；
- 每一个 chunk 必须携带完整元数据：法律名称、法条编号、类别标签、生效时间；
- 只入库现行有效法条，剔除废止条文（由调用方 quality_check 双重过滤）。

与原有 legal_rag/ingest.py::parse_law_text 的区别：
  原函数是"按行切"的宽松占位实现（每行一个chunk、无元数据），
  本模块是"按条切"的严格实现（一条法条=一个chunk，元数据齐全）。
原有函数保持不动，业务链路不受影响。
================================================================
"""
import re
from typing import Dict, List, Optional

import config
from legal_rag.schemas import LawChunk
from legal_rag.source_format import CATEGORY_AGENT_MAP

# 条号：第一条 / 第一百二十三条 / 第10条 均可
_ART_RE = re.compile(r"^\s*第\s*([零一二三四五六七八九十百千0-9〇]+)\s*条")
# 章/节标题：第一章 总则 / 第二节 劳务派遣
_CHAP_RE = re.compile(r"^\s*(第\s*[零一二三四五六七八九十百千0-9〇]+\s*[章节])\s*(.*)$")
# 目录行特征：含连续点号或省略号（"第一章 总则……3"）
_TOC_RE = re.compile(r"[\.．·]{2,}|[…]{2,}|…{2,}")
# 页眉页脚常见噪声
_NOISE_RES = [re.compile(r"^\s*[-—]?\s*\d+\s*[-—]?\s*$"),          # 单独页码 - 3 -
              re.compile(r"^\s*第\s*\d+\s*页\s*$")]
# 超长兜底：正文被压成一行时，在"第X条"前插换行
_INLINE_ART_RE = re.compile(r"(?<![\n。；：])(第\s*[零一二三四五六七八九十百千0-9〇]{1,8}\s*条)")

CN_DIGITS = "零一二三四五六七八九"


def int_to_cn_article(n: int) -> str:
    """整数 -> 中文条号数字部分（1->一，23->二十三，101->一百零一）"""
    if n <= 0:
        return str(n)
    if n < 10:
        return CN_DIGITS[n]
    if n < 20:
        return "十" + (CN_DIGITS[n % 10] if n % 10 else "")
    if n < 100:
        return CN_DIGITS[n // 10] + "十" + (CN_DIGITS[n % 10] if n % 10 else "")
    if n < 1000:
        s = CN_DIGITS[n // 100] + "百"
        rem = n % 100
        if rem == 0:
            return s
        if rem < 10:
            return s + "零" + CN_DIGITS[rem]
        return s + int_to_cn_article(rem)
    s = CN_DIGITS[n // 1000] + "千"
    rem = n % 1000
    if rem == 0:
        return s
    if rem < 100:
        return s + "零" + int_to_cn_article(rem)
    return s + int_to_cn_article(rem)


def cn_to_int(no: str) -> int:
    """中文/阿拉伯条号 -> 整数（第五百零九条 -> 509）；解析失败返回 0"""
    if not no:
        return 0
    s = re.sub(r"[^零一二三四五六七八九十百千0-9〇]", "", no)
    if not s:
        return 0
    if s.isdigit():
        return int(s)
    s = s.replace("〇", "零")
    digits = {c: i for i, c in enumerate(CN_DIGITS)}
    units = {"十": 10, "百": 100, "千": 1000}
    total, cur = 0, 0
    for ch in s:
        if ch in digits:
            cur = digits[ch]
        elif ch in units:
            total += (cur or 1) * units[ch]
            cur = 0
    return total + cur


def normalize_article_no(raw: str) -> str:
    """把条号规范成"第X条"中文形式（第10条 -> 第十条），保证元数据一致、便于检索与Guard比对"""
    m = re.search(r"第\s*([零一二三四五六七八九十百千0-9〇]+)\s*条", raw or "")
    if not m:
        return ""
    num = m.group(1)
    if num.isdigit():
        return f"第{int_to_cn_article(int(num))}条"
    return f"第{num.replace('〇', '零')}条"


def clean_law_text(text: str) -> str:
    """清洗导入的原文：统一换行、去目录行与页码、修正被压成一行的正文
    （输入一律来自本地文件或管理员上传，本模块不做任何联网取数）"""
    if not text:
        return ""
    t = text.replace("\r\n", "\n").replace("\r", "\n").replace("　", " ")
    lines = []
    for line in t.split("\n"):
        s = line.strip()
        if not s:
            continue
        if any(r.match(s) for r in _NOISE_RES):
            continue
        if _TOC_RE.search(s) and _ART_RE.match(s) is None:
            continue
        lines.append(s)
    t = "\n".join(lines)
    # 正文被压成一行（无换行）时，在条号前补换行，保证"一条一行"起头
    if len(re.findall(r"第\s*[零一二三四五六七八九十百千0-9〇]{1,8}\s*条", t)) > 3 and t.count("\n") < 5:
        t = _INLINE_ART_RE.sub(r"\n\1", t)
    return t.strip()


def split_law_articles(text: str, law_name: str, category: str = "",
                       revision: str = "", effective_date: str = "",
                       source: str = "knowledge_base",
                       status: str = "现行有效",
                       doc_id: str = "") -> List[LawChunk]:
    """
    严格按单法条粒度切片：一条法条 = 一个 chunk，禁止整章合并。

    返回的每个 LawChunk 均携带完整元数据：
      law_name / article_no / chapter / text
      + metadata: category, agent, scenario_tags, revision, effective_date, status, doc_id, seq
    """
    cleaned = clean_law_text(text)
    if not cleaned:
        return []

    mapping = CATEGORY_AGENT_MAP.get(category, {})
    agent = mapping.get("agent", "")
    tags = list(mapping.get("tags", []))

    raw_articles = _scan_articles(cleaned)

    chunks: List[LawChunk] = []
    for seq, (art_no_raw, chapter, body) in enumerate(raw_articles):
        article_no = normalize_article_no(art_no_raw)
        if not article_no:
            continue  # 无条号不入库：宁可少收，不可错收
        body = body.strip()
        if len(body) < 4:
            continue  # 空条文/只有标题，丢弃
        chunks.append(LawChunk(
            chunk_id=f"{law_name}|{article_no}",
            law_name=law_name,
            article_no=article_no,
            chapter=chapter,
            text=body,
            source=source,
            metadata={
                "category": category,
                "agent": agent,
                "scenario_tags": tags,
                "revision": revision,
                "effective_date": effective_date,
                "status": status,
                "doc_id": doc_id,
                "seq": seq,
                "article_int": cn_to_int(article_no),
            },
        ))
    return chunks


def _scan_articles(text: str):
    """
    扫描出 [(条号, 所属章节, 条文正文)]。
    章节按"最近的前置章标题"归属；条号行开始的连续内容都归入该条（含多款）。
    """
    lines = text.split("\n")
    # 预扫描：记录每个章标题所在行号，便于按"最近前置章"归属
    chapters = {}
    for i, line in enumerate(lines):
        m = _CHAP_RE.match(line)
        if m:
            chapters[i] = f"{m.group(1)} {m.group(2)}".strip()

    results = []
    cur_no: Optional[str] = None
    cur_buf: List[str] = []
    cur_start = -1

    def flush():
        if cur_no is not None:
            results.append((cur_no, _chapter_for(cur_start, chapters), "\n".join(cur_buf)))

    for i, line in enumerate(lines):
        m = _ART_RE.match(line)
        if m:
            flush()
            cur_no = line[m.start():m.end()].strip()
            cur_start = i
            cur_buf = [line[m.end():].strip()]
        elif i in chapters:
            # 章标题：先收尾上一条，再作为后续条文的章节归属
            if cur_no is not None:
                flush()
                cur_no, cur_buf, cur_start = None, [], -1
        else:
            if cur_no is not None:
                cur_buf.append(line)
    flush()
    return results


def _chapter_for(line_idx: int, chapters: Dict[int, str]) -> str:
    """取该条之前最近的章标题（目录区章标题会被真正的前置章标题覆盖）"""
    best = ""
    for idx in sorted(chapters):
        if idx <= line_idx:
            best = chapters[idx]
        else:
            break
    return best


def build_chunks_from_document(text: str, law_name: str, category: str = "",
                               revision: str = "", effective_date: str = "",
                               doc_id: str = "", source: str = "knowledge_base"):
    """对外统一入口：返回 (chunks, stats)；stats 用于入库自检报告"""
    chunks = split_law_articles(text, law_name=law_name, category=category,
                                revision=revision, effective_date=effective_date,
                                source=source, doc_id=doc_id)
    oversize = [c.article_no for c in chunks if len(c.text) > config.MAX_ARTICLE_CHARS]
    nums = sorted(c.metadata["article_int"] for c in chunks if c.metadata.get("article_int"))
    gaps = [f"第{int_to_cn_article(n)}条" for i, n in enumerate(nums[1:], 1) if n - nums[i - 1] > 1]
    stats = {
        "law_name": law_name,
        "category": category,
        "chunk_count": len(chunks),
        "article_count": len(chunks),
        "chapters": len({c.chapter for c in chunks if c.chapter}),
        "first_article": chunks[0].article_no if chunks else "",
        "last_article": chunks[-1].article_no if chunks else "",
        "oversize_articles": oversize[:20],
        "gap_articles": gaps[:20],
        "missing_metadata": [c.chunk_id for c in chunks
                             if not (c.law_name and c.article_no and c.metadata.get("category"))][:20],
    }
    return chunks, stats
