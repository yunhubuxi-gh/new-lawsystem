# -*- coding: utf-8 -*-
"""
核心模块 pytest 回归（离线，不调LLM、不依赖知识库内容）：
- log_utils 日志轮换；
- LLM 异常分类（字符串 → 异常类型的映射）；
- 合同审查流水线的纯函数逻辑（分段/定位/残缺检测/JSON提取）；
- 后置Guard残缺法条判定。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import log_utils
from llm_client import (LLMCallError, LLMContextOverflowError, LLMRateLimitError,
                        LLMTimeoutError, LLMClient)


# ---------- log_utils ----------
def test_log_append_creates_file(tmp_path):
    p = tmp_path / "sub" / "test.log"
    log_utils.append_line(p, "hello")
    log_utils.append_line(p, "world")
    assert p.read_text(encoding="utf-8").splitlines() == ["hello", "world"]


def test_log_rotation(tmp_path):
    p = tmp_path / "rot.log"
    log_utils.append_line(p, "x" * 200, max_bytes=100, backups=2)
    for i in range(5):
        log_utils.append_line(p, "y" * 200, max_bytes=100, backups=2)
    assert p.exists()
    assert p.stat().st_size <= 100 + 210  # 单条上限
    # 历史文件最多 backups 个
    histories = list(tmp_path.glob("rot.log.*"))
    assert len(histories) <= 2


# ---------- LLM 异常分类 ----------
def test_classify_timeout():
    try:
        LLMClient._classify_and_raise(Exception("request timed out after 120s"))
        assert False, "should raise"
    except LLMTimeoutError:
        pass


def test_classify_rate_limit():
    try:
        LLMClient._classify_and_raise(Exception("Error code: 429 - too many requests"))
        assert False, "should raise"
    except LLMRateLimitError:
        pass


def test_classify_context_overflow():
    try:
        LLMClient._classify_and_raise(Exception("This model's maximum context length is 65536 tokens"))
        assert False, "should raise"
    except LLMContextOverflowError:
        pass


def test_classify_other():
    try:
        LLMClient._classify_and_raise(Exception("connection reset by peer"))
        assert False, "should raise"
    except LLMCallError:
        pass


# ---------- 合同审查纯函数 ----------
def test_split_short_contract_single_segment():
    from multi_agents.contract_review import ContractReviewPipeline
    text = "第一条 甲方义务。\n第二条 乙方义务。"
    segs = ContractReviewPipeline.split_contract_segments(text)
    assert len(segs) == 1 and segs[0]["title"] == "全文"


def test_split_long_contract_at_clause_boundary():
    import config
    from multi_agents.contract_review import ContractReviewPipeline
    # 构造超过阈值、条款边界清晰的文本
    article = "第一条占位内容。" * 40 + "\n"
    text = article * 40  # 远超 CONTRACT_LONG_THRESHOLD
    segs = ContractReviewPipeline.split_contract_segments(text)
    assert len(segs) > 1
    for seg in segs:
        body = seg["text"]
        # 段内不从条款中间开始（段首是行首"第X条"或起始位置0）
        assert seg["start"] == 0 or body.lstrip().startswith("第")


def test_extract_json_object():
    from multi_agents.contract_review import ContractReviewPipeline
    raw = '```json\n{"grade":"B","risks":[]}\n```'
    data = ContractReviewPipeline._extract_json_object(raw)
    assert data == {"grade": "B", "risks": []}
    assert ContractReviewPipeline._extract_json_object("not json") is None


def test_parse_focus():
    from multi_agents.contract_review import ContractReviewPipeline
    assert ContractReviewPipeline.parse_focus("违约金, 押金、管辖法院") == ["违约金", "押金", "管辖法院"]
    assert ContractReviewPipeline.parse_focus("") == []


# ---------- 残缺法条检测 ----------
def test_incomplete_reason():
    from multi_agents.contract_review import ContractReviewPipeline
    assert ContractReviewPipeline._incomplete_reason("第七条如下") != ""  # 过短
    assert ContractReviewPipeline._incomplete_reason("当事人可以约定违约金，" ) != ""  # 非句末标点
    assert ContractReviewPipeline._incomplete_reason("当事人应当遵循诚信原则。") == ""  # 完整
    assert ContractReviewPipeline._incomplete_reason("内容省略如下……") != ""  # 省略号截断


# ---------- 套话剥除 ----------
def test_strip_boilerplate():
    from multi_agents.contract_review import ContractReviewPipeline
    s = "该条款显失公平。建议咨询专业律师。"
    assert ContractReviewPipeline._strip_boilerplate(s) == "该条款显失公平。"
    # 整句全是套话 → 原样保留不误伤
    keep = "建议咨询专业律师。"
    assert ContractReviewPipeline._strip_boilerplate(keep) == keep
