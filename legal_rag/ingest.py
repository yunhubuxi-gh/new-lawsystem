# -*- coding: utf-8 -*-
"""
法律知识库导入模块（预留接口，后续人工导入法律原始文件）
================================================================
硬性规则：本原型不生成任何法律原始文档素材。
人工将民法典、公司法、劳动合同法、刑法、行政法、民事诉讼法等
现行法律条文的 txt/docx 文件放入 knowledge_base/ 目录，然后执行：

    python scripts/import_laws.py

导入格式约定（txt）：
    每条法条一段，形如：
        【民法典 第一百四十三条】具备下列条件的民事法律行为有效：……
解析规则见本文件 parse_law_text()。
同时预留公开司法判例导入接口 import_precedents()。
"""
import json
import re
from pathlib import Path
from typing import List

import config
from legal_rag.schemas import LawChunk
from document_parse.parser import parse_document

# 匹配形如 【民法典 第一条】 / 《民法典》第十二条 / 第一百二十三条 等
ARTICLE_PATTERN = re.compile(
    r"【\s*(?P<law1>[^】]+?)\s*(?P<no1>第[零一二三四五六七八九十百千0-9]+条)\s*】"
    r"|《(?P<law2>[^》]+)》\s*(?P<no2>第[零一二三四五六七八九十百千0-9]+条)"
    r"|(?P<no3>第[零一二三四五六七八九十百千0-9]+条)"
)


def parse_law_text(text: str, default_law: str = "未标注法律名称") -> List[LawChunk]:
    """将法律全文文本切分为法条块，并提取元数据（法条编号、章节占位）。"""
    chunks: List[LawChunk] = []
    chapter = ""
    idx = 0
    for para in text.split("\n"):
        para = para.strip()
        if not para:
            continue
        if para.startswith("第") and ("章" in para[:8] or "节" in para[:8]) and "条" not in para[:12]:
            chapter = para  # 章节标题行
            continue
        m = ARTICLE_PATTERN.search(para)
        law_name = default_law
        article_no = ""
        if m:
            if m.group("law1"):
                law_name, article_no = m.group("law1"), m.group("no1")
            elif m.group("law2"):
                law_name, article_no = m.group("law2"), m.group("no2")
            else:
                article_no = m.group("no3")
        chunks.append(LawChunk(
            chunk_id=f"chunk-{idx}",
            law_name=law_name,
            article_no=article_no or "未解析出条号",
            chapter=chapter,
            text=para,
        ))
        idx += 1
    return chunks


def load_knowledge_base_files() -> List[LawChunk]:
    """读取 knowledge_base/ 下全部人工导入的法律文档（txt/pdf/docx）。"""
    all_chunks: List[LawChunk] = []
    kb_dir: Path = config.KNOWLEDGE_BASE_DIR
    if not kb_dir.exists():
        return all_chunks
    for f in sorted(kb_dir.glob("*")):
        if f.suffix.lower() not in {".txt", ".pdf", ".docx"}:
            continue
        try:
            text = parse_document(str(f))
        except Exception as e:  # 单个文件解析失败不影响整体导入
            print(f"[ingest] 跳过无法解析的文件 {f.name}: {e}")
            continue
        all_chunks.extend(parse_law_text(text, default_law=f.stem))
    return all_chunks


def import_precedents(precedent_texts: List[dict]) -> List[LawChunk]:
    """
    预留公开司法判例导入接口。
    precedent_texts: [{"case_no": "...", "title": "...", "text": "..."}]
    """
    chunks = []
    for i, p in enumerate(precedent_texts):
        chunks.append(LawChunk(
            chunk_id=f"precedent-{i}",
            law_name=f"判例：{p.get('title', '')}",
            article_no=p.get("case_no", ""),
            text=p.get("text", ""),
            source="precedent",
        ))
    return chunks


def save_chunks(chunks: List[LawChunk]) -> None:
    config.CHUNKS_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.CHUNKS_PATH.write_text(
        json.dumps([c.model_dump() for c in chunks], ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
