# -*- coding: utf-8 -*-
"""
流式预览友好化（P0-续-5）：把流式到达的 JSON 文本转成用户可读的进度提示。
纯逻辑模块（不依赖 streamlit），便于离线自测。
后端 JSON 生成逻辑完全不变，仅改变前端预览的渲染方式。
"""
import re

# 每条风险对象都含 "quote" 字段 → 以其出现次数估算已识别的风险条数
_RISK_MARK = '"quote"'
_GRADE_RE = re.compile(r'"grade"\s*:\s*"([ABCD])"')


def stream_progress_text(acc: str) -> str:
    """根据流式累计文本生成友好进度提示。
    - 不展示任何原始 JSON 内容（花括号/字段名/引号等一律不出现）；
    - 已识别风险条数按风险对象标记实时计数；
    - 总评级一旦输出即展示；
    - 空文本/异常输入返回通用生成中提示，绝不抛错。"""
    acc = acc or ""
    n = acc.count(_RISK_MARK)
    lines = ["🟡 **正在审查，报告生成中…**"]
    if n:
        lines.append(f"已识别 **{n}** 条风险点…")
    g = _GRADE_RE.search(acc)
    if g:
        lines.append(f"合同公平性总评级：**{g.group(1)}**")
    lines.append("_（实时进度，最终结果以审查完成后渲染的完整报告为准）_")
    return "\n\n".join(lines)
