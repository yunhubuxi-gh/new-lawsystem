# -*- coding: utf-8 -*-
"""
法律知识库导入脚本（人工扩充知识库用）
用法：
    1. 将法律原文（txt/docx/pdf）放入 knowledge_base/ 目录；
       txt 格式约定：每条法条一段，推荐 【民法典 第一百四十三条】条文内容… 的标注形式；
    2. 执行 python scripts/import_laws.py
    3. 索引写入 data/，供全部Agent检索复用。
预留：公开司法判例可通过 legal_rag.ingest.import_precedents() 导入。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from legal_rag.ingest import load_knowledge_base_files
from legal_rag.retriever import get_rag


def main():
    chunks = load_knowledge_base_files()
    if not chunks:
        print("knowledge_base/ 目录中没有可导入的法律文件。")
        print("请人工将民法典、公司法、劳动合同法、刑法、行政法、民事诉讼法等")
        print("现行法律条文txt/docx/pdf放入 knowledge_base/ 后重新执行本脚本。")
        print("（本原型不自动生成法律原始文档素材，需后续人工导入。）")
        return
    rag = get_rag()
    rag.build(chunks)
    print(f"导入完成：共 {len(chunks)} 个法条块，索引已保存到 data/。")


if __name__ == "__main__":
    main()
