# -*- coding: utf-8 -*-
"""
批量导入官方法律原文到知识库（管理员用）
================================================================
前置：请先**从官方渠道**取得现行有效法律原文（txt/docx/pdf），
      放入 knowledge_base/<类别>/ 目录下。本脚本不下载、不生成、不改写任何法条内容。

目录与元数据映射（与 legal_rag/source_format.py 的 CATEGORY_AGENT_MAP 一致）：
    knowledge_base/宪法基础/      -> router
    knowledge_base/民商事核心/    -> civil_agent
    knowledge_base/劳动用工/      -> labor_agent
    knowledge_base/刑事风险/      -> criminal_agent
    knowledge_base/行政合规/      -> admin_compliance_agent
    knowledge_base/民生维权/      -> civil_agent
    knowledge_base/金融借贷/      -> civil_agent
    knowledge_base/知识产权/      -> civil_agent
    knowledge_base/国企专项合规/  -> admin_compliance_agent

文件首行可选元数据注释（强烈建议填写，用于法条溯源与版本过滤）：
    #法律名称=中华人民共和国劳动合同法 #修订=2012修正 #生效=2013-07-01

用法：
    python scripts/import_laws_batch.py                 # 导入全部
    python scripts/import_laws_batch.py --only 劳动用工  # 只导入指定类别
    python scripts/import_laws_batch.py --list          # 只列出将导入的文件，不入库
================================================================
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from legal_rag.kb_manager import get_kb_manager
from legal_rag.source_format import CATEGORY_AGENT_MAP

META_PAT = re.compile(r"#\s*(\w+)\s*=\s*([^\s#]+)")
SKIP_NAMES = {"readme.txt", "readme.md"}


def read_meta(path: Path) -> dict:
    """读取文件首行的 #键=值 元数据注释（仅读首行，不解析正文）"""
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as f:
            first = f.readline()
        return dict(META_PAT.findall(first)) if first.startswith("#") else {}
    except Exception:
        return {}


def iter_source_files(kb_dir: Path, only: str = ""):
    if not kb_dir.exists():
        return
    for cat_dir in sorted(p for p in kb_dir.iterdir() if p.is_dir()):
        if only and cat_dir.name != only:
            continue
        if cat_dir.name not in CATEGORY_AGENT_MAP:
            print(f"[跳过] 未在 CATEGORY_AGENT_MAP 登记的类别目录：{cat_dir.name}")
            continue
        for f in sorted(cat_dir.glob("*")):
            if f.name.lower() in SKIP_NAMES or f.suffix.lower() not in {".txt", ".docx", ".pdf"}:
                continue
            yield cat_dir.name, f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="只导入指定类别目录")
    ap.add_argument("--list", action="store_true", help="只列出文件，不入库")
    args = ap.parse_args()

    kb = get_kb_manager()
    files = list(iter_source_files(config.KNOWLEDGE_BASE_DIR, args.only))
    if not files:
        print(f"{config.KNOWLEDGE_BASE_DIR} 下没有可导入的法律源文件。")
        print("请先从官方渠道下载现行有效法律原文（txt/docx/pdf），按类别放入 knowledge_base/<类别>/。")
        print("（本脚本不下载、不生成任何法条内容。）")
        return

    print(f"待导入文件 {len(files)} 个：")
    for cat, f in files:
        meta = read_meta(f)
        print(f"  [{cat}] {f.name}｜法律名称={meta.get('法律名称', f.stem)}｜"
              f"修订={meta.get('修订', '-')}｜生效={meta.get('生效', '-')}")
    if args.list:
        return

    print("\n开始导入…")
    ok = fail = 0
    for cat, f in files:
        meta = read_meta(f)
        res = kb.ingest_file(str(f), law_name=meta.get("法律名称", ""), category=cat,
                             revision=meta.get("修订", ""), effective_date=meta.get("生效", ""))
        if res.get("ok"):
            d = res["document"]
            ok += 1
            print(f"  ✅ [{cat}] {d['law_name']}：{d['chunk_count']} 条"
                  f"（剔除 废止{res.get('removed_repealed',0)}/重复{res.get('removed_duplicated',0)}"
                  f"/不完整{res.get('removed_invalid',0)}）")
        else:
            fail += 1
            print(f"  ❌ [{cat}] {f.name}：{res.get('error')}")

    sm = kb.summary()
    print(f"\n导入完成：成功 {ok} 个、失败 {fail} 个。")
    print(f"知识库现有：{sm['total_documents']} 部法律 / {sm['total_chunks']} 条法条"
          f"｜向量后端：{sm['vector_backend']}")
    print("下一步：python scripts/kb_selfcheck.py   # 生成入库自检报告并做检索验证")


if __name__ == "__main__":
    main()
