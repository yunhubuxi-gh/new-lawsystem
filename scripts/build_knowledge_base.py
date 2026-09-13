# -*- coding: utf-8 -*-
"""
全量知识库入库构建脚本（批量、结构化、分门类）
================================================================
流程：
1. 扫描 knowledge_base/<类别>/ 下全部源文件（JSONL 结构化 / TXT 官方原文）；
2. 按法条粒度精准切片，绑定元数据：法律名称、法条编号、章节、修订/生效时间、
   适用场景标签、主责Agent（按类别目录映射）；
3. 质量自检：剔除重复、剔除废止/被替代法律、法条完整性校验、高频法律缺失清单；
4. 构建统一 BM25+FAISS 混合检索索引；
5. 自动生成《法律知识库入库清单报告》（data/入库清单报告.md）。
用法：python scripts/build_knowledge_base.py
"""
import json
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from legal_rag.ingest import parse_law_text
from legal_rag.quality_check import check_chunks
from legal_rag.retriever import get_rag
from legal_rag.schemas import LawChunk
from legal_rag.source_format import CATEGORY_AGENT_MAP
import config

META_PAT = re.compile(r"#\s*(\w+)\s*=\s*(\S+)")


def load_jsonl(path: Path):
    """结构化JSONL源文件：每行一条法条，含完整元数据"""
    chunks = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        chunks.append(LawChunk(
            chunk_id="", law_name=d.get("law_name", path.stem), article_no=d.get("article_no", ""),
            chapter=d.get("chapter", ""), text=d.get("text", ""),
            source="official_flk" if d.get("source") == "official_flk" else "knowledge_base",
            metadata={"revision": d.get("revision", ""), "effective_date": d.get("effective_date", ""),
                      "status": d.get("status", "现行有效")},
        ))
    return chunks


def load_txt(path: Path, category: str):
    """TXT官方原文：首行可选元数据注释 #法律名称=xxx #修订=2020修正 #生效=2021-01-01"""
    text = path.read_text(encoding="utf-8", errors="ignore")
    meta = dict(META_PAT.findall(text.split("\n", 1)[0])) if text.startswith("#") else {}
    law_default = meta.get("法律名称", path.stem)
    chunks = parse_law_text(text, default_law=law_default)
    mapping = CATEGORY_AGENT_MAP.get(category, {})
    for c in chunks:
        c.metadata.update({"revision": meta.get("修订", ""), "effective_date": meta.get("生效", ""),
                           "status": "现行有效", "agent": mapping.get("agent", ""),
                           "scenario_tags": mapping.get("tags", []), "category": category})
    return chunks


def bind_category(chunks, category):
    mapping = CATEGORY_AGENT_MAP.get(category, {})
    for c in chunks:
        c.metadata.setdefault("agent", mapping.get("agent", ""))
        c.metadata.setdefault("scenario_tags", mapping.get("tags", []))
        c.metadata.setdefault("category", category)
    return chunks


def main():
    kb = config.KNOWLEDGE_BASE_DIR
    all_chunks, per_cat_files = [], []
    if kb.exists():
        for cat_dir in sorted(p for p in kb.iterdir() if p.is_dir()):
            category = cat_dir.name
            for f in sorted(cat_dir.glob("*")):
                if f.name.lower().startswith("readme") or f.suffix.lower() not in {".jsonl", ".txt"}:
                    continue  # 说明文件跳过；docx/pdf 仍走 ingest.load_knowledge_base_files 兼容路径
                if f.suffix.lower() == ".jsonl":
                    chunks = bind_category(load_jsonl(f), category)
                else:
                    chunks = bind_category(load_txt(f, category), category)
                if chunks:
                    per_cat_files.append((category, f.name, len(chunks)))
                all_chunks.extend(chunks)

    # ---- 质量自检 ----
    cleaned, report = check_chunks(all_chunks)

    # ---- 构建统一混合检索索引 ----
    rag = get_rag()
    rag.build(cleaned)

    # ---- 生成《法律知识库入库清单报告》 ----
    lines = [f"# 法律知识库入库清单报告", "",
             f"- 生成时间：{date.today().isoformat()}",
             f"- 原始解析法条：{report['total_raw']} 条",
             f"- **有效入库：{report['total_clean']} 条**（剔除重复 {report['dedup_removed']}、"
             f"废止/非现行 {report['repealed_removed']}、不完整 {report['invalid_removed']}）", "",
             "## 入库法律清单（名称 / 条数 / 主责Agent / 适用场景 / 修订版本）", ""]
    for name, s in sorted(report["laws"].items(), key=lambda kv: -kv[1]["count"]):
        gaps = f"；⚠️ 条号断档：{s['gap_articles']}" if s.get("gap_articles") else ""
        lines.append(f"- **{name}**：{s['count']} 条｜Agent：{s['agent'] or '-'}｜"
                     f"场景：{'、'.join(s['tags']) or '-'}｜修订：{s['revision'] or '-'}{gaps}")
    lines += ["", "## 缺失高频法律（需人工补充官方原文）", ""]
    if report["missing_laws"]:
        for cat, miss in report["missing_laws"].items():
            lines.append(f"- 【{cat}】{'、'.join(miss)}")
    else:
        lines.append("- 无，清单内全部法律均已入库 ✅")
    report_path = config.BASE_DIR / "data" / "入库清单报告.md"
    report_path.parent.mkdir(exist_ok=True)
    report_path.write_text("\n".join(lines), encoding="utf-8")

    print(f"入库完成：有效法条 {report['total_clean']} 条，索引已构建。")
    print(f"清单报告：{report_path}")
    for cat, fname, n in per_cat_files:
        print(f"  [{cat}] {fname}: {n} 条")


if __name__ == "__main__":
    main()
