# -*- coding: utf-8 -*-
"""
知识库入库自检脚本：输出《入库自检报告》
================================================================
用法：
    python scripts/kb_selfcheck.py              # 对当前知识库做自检（不改变知识库内容）
    python scripts/kb_selfcheck.py --fixture    # 先入库 samples/fixture_laws_demo.txt（测试夹具）再自检

自检内容：
1. 入库清单：法律名称 / 条数 / 类别标签 / 主责Agent / 入库时间；
2. 入库总量：法条总数、类别分布、向量后端（ChromaDB / FAISS / numpy）；
3. 检索测试：对若干关键词直接调RAG检索接口，逐条列出命中的法条片段+元数据+得分；
4. 结论：明确说明当前知识库是否为空、是否只有测试夹具、命中情况。

⚠️ 重要：报告会如实标注知识库中是否含真实法条。
   --fixture 模式入库的是**虚构测试夹具**，仅用于验证管线，绝不能作为法律依据。
================================================================
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from legal_rag.kb_manager import get_kb_manager
from legal_rag.retriever import get_rag

FIXTURE = Path(__file__).resolve().parent.parent / "samples" / "fixture_laws_demo.txt"

# 任务要求的三组验证检索词（需真实法条入库后方可命中）
REQUIRED_QUERIES = ["民法典 租赁合同", "劳动合同法 试用期", "刑法 帮信罪"]
# 测试夹具模式下的验证检索词（对应夹具中的虚构条文）
FIXTURE_QUERIES = ["租赁合同 押金", "试用期 工资", "帮助信息网络犯罪活动 银行卡出借"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture", action="store_true", help="先入库测试夹具再自检")
    ap.add_argument("--top-k", type=int, default=5)
    args = ap.parse_args()

    kb = get_kb_manager()
    rag = get_rag()

    lines = ["# 法律知识库入库自检报告", "",
             f"- 生成时间：{date.today().isoformat()}",
             f"- 检索后端：向量={rag.vector_backend()}｜关键词=BM25"
             f"（分词={'jieba' if config.USE_JIEBA else 'bigram'}，权重={config.BM25_WEIGHT}）"
             f"｜Reranker={'已启用' if rag._reranker else '未启用（依赖未装时自动跳过）'}", ""]

    if args.fixture:
        if not FIXTURE.exists():
            print(f"未找到测试夹具：{FIXTURE}")
            return
        res = kb.ingest_file(str(FIXTURE), law_name="中华人民共和国示例测试法",
                             category="民商事核心", revision="测试夹具", effective_date="")
        lines += ["## 测试夹具入库", "",
                  f"- 夹具文件：`samples/fixture_laws_demo.txt`（**虚构内容，非真实法条**）",
                  f"- 入库结果：{'成功，' + str(res.get('document', {}).get('chunk_count', 0)) + ' 条' if res.get('ok') else '失败：' + str(res.get('error'))}",
                  ""]

    docs = kb.list_documents()
    sm = kb.summary()

    # ---------- 1. 入库清单 ----------
    lines += ["## 一、入库清单", ""]
    if docs:
        lines += ["| 法律名称 | 类别标签 | 法条条数 | 主责Agent | 修订版本 | 入库时间 |",
                  "|---|---|---|---|---|---|"]
        for d in docs:
            lines.append(f"| {d.get('law_name')} | {d.get('category')} | "
                         f"{d.get('chunk_count_now', 0)} | {d.get('agent') or '-'} | "
                         f"{d.get('revision') or '-'} | {d.get('ingested_at')} |")
    else:
        lines.append("- **知识库为空**：尚无任何法律条文入库。")
    lines += ["", f"- **入库法律数**：{sm['total_documents']}",
              f"- **入库法条总chunk数**：{sm['total_chunks']}",
              f"- 索引内法条数：{sm['total_chunks_in_index']}",
              f"- 向量后端：{sm['vector_backend']}",
              f"- ChromaDB 状态：{json.dumps(rag.chroma.status(), ensure_ascii=False)}", ""]
    if sm["by_category"]:
        lines += ["### 按类别标签分布", ""]
        for k, v in sm["by_category"].items():
            lines.append(f"- {k}：{v} 条")
        lines.append("")

    # ---------- 2. 检索测试 ----------
    has_real = any("夹具" not in (d.get("revision") or "") and "示例" not in (d.get("law_name") or "")
                   for d in docs)
    queries = list(REQUIRED_QUERIES) + (FIXTURE_QUERIES if (args.fixture or not has_real) else [])

    lines += ["## 二、检索测试", "",
              "直接调用RAG检索接口（不经过Agent、不经过Guard），验证法条能否被正确召回。", ""]
    for q in queries:
        res = kb.retrieval_test(q, top_k=args.top_k)
        lines += [f"### 检索词：`{q}`", "",
                  f"- 命中数：**{res.get('hit_count', 0)}**"]
        if not res.get("evidences"):
            lines += [f"- 结果：{res.get('message', '未检索到')}", ""]
            continue
        lines += ["", "| # | 法律名称 | 法条编号 | 章节 | 得分 | 检索来源 | 条文片段 |",
                  "|---|---|---|---|---|---|---|"]
        for i, e in enumerate(res["evidences"], 1):
            snippet = e["text"].replace("\n", " ")[:60]
            lines.append(f"| {i} | {e['law_name']} | {e['article_no']} | "
                         f"{e.get('chapter') or '-'} | {e['score']} | {e['search_type']} | {snippet}… |")
        lines.append("")

    # ---------- 3. 结论 ----------
    lines += ["## 三、结论", ""]
    if not docs:
        lines += ["1. 知识库当前为空，检索必然无结果——这是**预期行为**，系统按防幻觉铁律"
                  "返回『未检索到相关法条依据』，不会编造法条。",
                  "2. 请管理员从官方渠道取得现行有效法律原文后，经知识库管理页"
                  "（或 scripts/import_laws_batch.py）入库，再重跑本自检。", ""]
    elif not has_real:
        lines += ["1. 知识库中**只有测试夹具**（虚构条文），用于验证切片→元数据→向量化→检索管线通畅；",
                  "2. 夹具条文**不是真实法条**，不得作为任何法律判断的依据；",
                  "3. 真实法条入库后，请重跑本自检，届时『民法典 租赁合同』等检索词应能命中对应法条。", ""]
    else:
        hit = sum(1 for q in REQUIRED_QUERIES if kb.retrieval_test(q, top_k=args.top_k)["hit_count"] > 0)
        lines += [f"1. 知识库含真实法条，三组要求检索词命中 {hit}/{len(REQUIRED_QUERIES)}；",
                  "2. 未命中的检索词请用知识库管理页的【检索测试面板】查看检索日志定位"
                  "（关键词是否出现在法条正文、是否被类别/Agent过滤）。", ""]

    out = config.BASE_DIR / "data" / "入库自检报告.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")

    print(f"入库法律数：{sm['total_documents']}｜入库法条数：{sm['total_chunks']}｜"
          f"向量后端：{sm['vector_backend']}")
    for q in queries:
        r = kb.retrieval_test(q, top_k=args.top_k)
        print(f"  检索 {q!r} -> 命中 {r.get('hit_count', 0)} 条")
    print(f"自检报告：{out}")


if __name__ == "__main__":
    main()
