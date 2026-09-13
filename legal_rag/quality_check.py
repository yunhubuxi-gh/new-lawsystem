# -*- coding: utf-8 -*-
"""
入库质量自检模块：
1. 剔除重复法条（同一 law_name+article_no 仅保留一条）；
2. 剔除废止法律（REPEALED_LAWS 黑名单 + status!=现行有效）；
3. 法条粒度完整性检查（缺失条号、空文本）；
4. 高频民生法律缺失清单（对照 REQUIRED_LAWS_CHECKLIST）。
"""
import re
from typing import List, Tuple

from legal_rag.schemas import LawChunk
from legal_rag.source_format import REPEALED_LAWS, REQUIRED_LAWS_CHECKLIST

CN_NUM = "零一二三四五六七八九十百千"


def check_chunks(chunks: List[LawChunk]) -> Tuple[List[LawChunk], dict]:
    """返回（清洗后的chunks, 自检报告dict）"""
    report = {"total_raw": len(chunks), "dedup_removed": 0, "repealed_removed": 0,
              "invalid_removed": 0, "missing_laws": {}, "laws": {}}

    seen, cleaned = set(), []
    for c in chunks:
        # 规则2：剔除废止/被替代法律
        if any(rp in c.law_name for rp in REPEALED_LAWS) or c.metadata.get("status") not in (None, "", "现行有效"):
            report["repealed_removed"] += 1
            continue
        # 规则3：法条粒度完整性
        text = c.text.strip()
        if len(text) < 6 or c.article_no in ("", "未解析出条号") or not re.search(f"第[{CN_NUM}0-9]+条", c.article_no):
            report["invalid_removed"] += 1
            continue
        # 规则1：重复剔除（同法同名同条号）
        key = (c.law_name, c.article_no)
        if key in seen:
            report["dedup_removed"] += 1
            continue
        seen.add(key)
        cleaned.append(c)

    # 按法律统计条数
    for c in cleaned:
        stat = report["laws"].setdefault(c.law_name, {"count": 0, "agent": c.metadata.get("agent", ""),
                                                      "tags": c.metadata.get("scenario_tags", []),
                                                      "revision": c.metadata.get("revision", ""),
                                                      "articles": set()})
        stat["count"] += 1
        stat["articles"].add(c.article_no)

    # 高频法律缺失自检（检查到"法律已导入"粒度 + 同法内条号断档提示）
    missing = {}
    for cat, laws in REQUIRED_LAWS_CHECKLIST.items():
        miss = [l for l in laws if l not in report["laws"]]
        if miss:
            missing[cat] = miss
    report["missing_laws"] = missing
    # 条号断档（抽查）：把中文条号序数转成整数做连续性检查
    for name, stat in report["laws"].items():
        nums = sorted(_cn_to_int(a) for a in stat["articles"])
        gaps = [n for i, n in enumerate(nums[1:], 1) if n - nums[i - 1] > 1] if nums and all(n for n in nums) else []
        stat["gap_articles"] = gaps[:20]
        stat["articles"] = stat["count"]  # 序列化时用计数替代set
    report["total_clean"] = len(cleaned)
    return cleaned, report


def _cn_to_int(no: str) -> int:
    """中文条号转整数（支持 第X条 与阿拉伯数字），如 第五百零九条 -> 509"""
    m = re.search(f"第([{CN_NUM}0-9]+)条", no or "")
    if not m:
        return 0
    s = m.group(1)
    if s.isdigit():
        return int(s)
    digits = {c: i for i, c in enumerate("零一二三四五六七八九")}
    units = {"十": 10, "百": 100, "千": 1000}
    total, cur = 0, 0
    for ch in s:
        if ch in digits:
            cur = digits[ch]
        elif ch in units:
            u = units[ch]
            total += (cur or 1) * u
            cur = 0
    return total + cur
