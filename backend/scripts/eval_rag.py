# -*- coding: utf-8 -*-
"""RAG 检索效果评测（论文第五章实验一：检索优化对比）。

用法：
    cd backend
    QUERY_EXPAND=0 .venv/Scripts/python.exe -m scripts.eval_rag    # 改造前
    QUERY_EXPAND=1 .venv/Scripts/python.exe -m scripts.eval_rag    # 改造后

指标：
    Hit@6      前 6 条证据中是否命中任一期望法条（业务上最终交给模型的就是 6 条）
    Recall     期望法条被召回的比例（前 12 条池内）
    MRR        首个命中位置的倒数排名均值

评测集只收录知识库内确实存在的法条，避免把"库里没有"误记为"检索不到"。
"""
from __future__ import annotations

import os
import sys

# 允许以 -m scripts.eval_rag 方式运行
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app.rag import get_rag  # noqa: E402  兼容层已处理父目录 sys.path

# (口语提问, [(法名关键词, 条号), ...])
CASES = [
    ("我在公司干了两年没签劳动合同，现在被辞退了，能要什么赔偿？",
     [("劳动合同法", "第八十二条"), ("劳动合同法", "第八十七条"), ("劳动合同法", "第四十七条")]),
    ("老板拖欠我三个月工资一直不给，我该怎么办？",
     [("劳动合同法", "第八十五条"), ("劳动合同法", "第三十条"), ("劳动法", "第五十条")]),
    ("租房到期房东一直不退我押金，说墙面有划痕要全扣",
     [("民法典", "第七百三十三条"), ("民法典", "第七百零三条"), ("民法典", "第七百一十一条")]),
    ("合同约定的违约金是合同总额的一半，实在太高了能少给点吗",
     [("民法典", "第五百八十五条")]),
    ("公司跟我签三年合同，试用期却定了八个月，合法吗",
     [("劳动合同法", "第十九条")]),
    ("公司天天让我加班到十点，从来不付加班费",
     [("劳动法", "第四十四条"), ("劳动合同法", "第三十一条")]),
    ("我爸在工厂上班被机器压伤了手，怎么申请工伤认定",
     [("工伤保险条例", "第十四条"), ("工伤保险条例", "第十七条")]),
    ("朋友借我五万块到期不还，当时没打借条只有转账记录",
     [("民法典", "第六百六十七条"), ("民法典", "第六百七十九条"),
      ("民间借贷", "第十七条"), ("民间借贷", "第十六条")]),
    ("在网上买到假冒名牌包，商家不给退能要求三倍赔偿吗",
     [("消费者权益保护法", "第五十五条"), ("消费者权益保护法", "第二十四条")]),
    ("开车被追尾了人受伤，修车费和医药费该找谁赔",
     [("民法典", "第一千二百一十三条"), ("道路交通安全法", "第七十六条")]),
]


# 留出集：**未参与词典调参**，用于检验扩展词典的泛化能力（防过拟合）。
# 若留出集指标明显低于调参集，说明词典只贴合了调参样例，结论不能外推。
HOLDOUT = [
    ("快递公司把我寄的东西弄丢了，只肯赔运费怎么办",
     [("民法典", "第八百三十二条")]),
    ("公司从来不给我缴社保，我能不能要求补缴",
     [("社会保险法", "第五十八条"), ("社会保险法", "第六十三条")]),
    ("楼上邻居家装修漏水，把我家墙面泡坏了一直不处理",
     [("民法典", "第二百八十八条"), ("民法典", "第一千一百六十五条")]),
    ("我和老婆要离婚，孩子的抚养权一般会判给谁",
     [("民法典", "第一千零八十四条")]),
    ("公司让我签一份自愿放弃缴纳社保的协议，签了有效吗",
     [("劳动合同法", "第二十六条"), ("社会保险法", "第五十八条")]),
]


# 极短口语集：测"用户只打几个字"时的鲁棒性（真实使用中很常见）。
# 建成后未再回头调词典，因此可作为独立的泛化证据。
SHORT = [
    ("房东不退押金", [("民法典", "第七百三十三条"), ("民法典", "第七百零三条")]),
    ("被辞退有补偿吗", [("劳动合同法", "第四十七条"), ("劳动合同法", "第八十七条")]),
    ("工伤怎么赔偿", [("工伤保险条例", "第十四条"), ("工伤保险条例", "第三十七条")]),
    ("借钱不还没借条", [("民间借贷", "第十六条"), ("民法典", "第六百六十七条")]),
    ("买到假货能退吗", [("消费者权益保护法", "第二十四条"), ("消费者权益保护法", "第五十五条")]),
]


# 盲测集：建库后**只看一次结果、不再调整词典**，用于给出可信的泛化结论。
BLIND = [
    ("公司突然把我调岗还降薪，我不同意能拒绝吗", [("劳动合同法", "第三十五条")]),
    ("借条上没写利息，我还能主张利息吗", [("民法典", "第六百八十条")]),
    ("租的房子被房东卖了，新房东让我搬走合法吗", [("民法典", "第七百二十五条")]),
    ("买到的手机是翻新机冒充全新机，能要求三倍赔偿吗", [("消费者权益保护法", "第五十五条")]),
    ("合同签了对方一直不交货，我能解除合同吗", [("民法典", "第五百六十三条")]),
]


def match(ev, expect) -> bool:
    law_kw, art = expect
    return law_kw in ev.law_name and ev.article_no == art


def main() -> None:
    if "--all" in sys.argv:
        cases, tag = CASES + HOLDOUT + SHORT + BLIND, "全集(25条)"
    elif "--blind" in sys.argv:
        cases, tag = BLIND, "盲测集"
    elif "--short" in sys.argv:
        cases, tag = SHORT, "短查询集"
    elif "--holdout" in sys.argv:
        cases, tag = HOLDOUT, "留出集"
    else:
        cases, tag = CASES, "调参集"
    rag = get_rag()
    flag = os.getenv("QUERY_EXPAND", "1")
    print(f"{tag}｜QUERY_EXPAND={flag}"
          f"｜知识库 {len(rag.chunks)} 条｜向量 {rag.vector_backend()}")
    print("-" * 78)

    hit6 = recall_sum = 0
    mrr_sum = 0.0
    for query, expects in cases:
        res = rag.search(query, top_k=12)
        evs = res.evidences
        ranks = [r for r, e in enumerate(evs, 1) if any(match(e, x) for x in expects)]
        first = min(ranks) if ranks else 0
        h6 = 1 if first and first <= 6 else 0
        rec = sum(1 for x in expects if any(match(e, x) for e in evs)) / len(expects)
        hit6 += h6
        recall_sum += rec
        mrr_sum += (1.0 / first) if first else 0.0
        got = evs[0].law_name.replace("中华人民共和国", "")[:8] + " " + evs[0].article_no if evs else "无"
        print(f"{'✓' if h6 else '✗'} {query[:22]:<24} 首位={got:<18} 期望命中位={first or '-'}")

    n = len(cases)
    print("-" * 78)
    print(f"Hit@6 = {hit6}/{n} = {hit6 / n:.0%}｜Recall@{12} = {recall_sum / n:.0%}"
          f"｜MRR = {mrr_sum / n:.3f}")


if __name__ == "__main__":
    main()
