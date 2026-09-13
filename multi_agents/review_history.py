# -*- coding: utf-8 -*-
"""
审查历史持久化（「审查→修改→复检」方案·第1步）
================================================================
- 每次审查成功后自动落盘 data/reviews/<时间>_<合同名>.json；
- 内容：报告数据 + Guard结果 + 原始合同文本 + 全链路耗时诊断；
  （原始合同文本同时为后续"复检对比"功能预留）
- list_reviews / load_review / clear_all 供前端历史选择器使用；
- 纯本地文件存储，不联网；业务审查链路零改动（保存失败不阻断审查）。
"""
import json
import re
from datetime import datetime
from pathlib import Path
from typing import List, Optional

import config

HISTORY_DIR = config.BASE_DIR / "data" / "reviews"


def _safe_name(name: str) -> str:
    """文件名安全化：去除路径分隔与非法字符"""
    s = re.sub(r"[\\/:*?\"<>|\s]+", "_", (name or "未命名").strip())
    return s[:60] or "未命名"


def save_review(doc_name: str, our_role: str, focus: str,
                data: dict, guard: dict, original_text: str,
                perf: Optional[dict] = None) -> Optional[str]:
    """保存一次审查记录，返回文件名；失败返回None（绝不阻断审查主流程）。"""
    try:
        HISTORY_DIR.mkdir(parents=True, exist_ok=True)
        rs = data.get("risk_summary") or {}
        entry = {
            "meta": {
                "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "doc_name": doc_name or "未命名",
                "our_role": our_role or "",
                "focus": focus or "",
                "risks_total": rs.get("total", 0),
                "risks_high": rs.get("high", 0),
                "risks_medium": rs.get("medium", 0),
                "risks_low": rs.get("low", 0),
                "grade": (data.get("fairness") or {}).get("grade", ""),
                "guard_passed": bool(guard.get("passed")),
            },
            "data": data,
            "guard": guard,
            "original_text": original_text or "",
            "perf": perf,
        }
        fname = f"{datetime.now():%Y%m%d_%H%M%S}_{_safe_name(doc_name)}.json"
        (HISTORY_DIR / fname).write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
        # 仅保留最近50份，防止目录无限增长
        files = sorted(HISTORY_DIR.glob("*.json"))
        for f in files[:-50]:
            f.unlink(missing_ok=True)
        return fname
    except Exception:
        return None


def list_reviews() -> List[dict]:
    """列出历史记录（按时间倒序），供选择器展示"""
    out = []
    if not HISTORY_DIR.exists():
        return out
    for f in sorted(HISTORY_DIR.glob("*.json"), reverse=True):
        try:
            e = json.loads(f.read_text(encoding="utf-8"))
            m = e.get("meta", {})
            out.append({
                "file": f.name,
                "time": m.get("time", ""),
                "doc_name": m.get("doc_name", ""),
                "our_role": m.get("our_role", ""),
                "risks_total": m.get("risks_total", 0),
                "grade": m.get("grade", ""),
                "guard_passed": m.get("guard_passed", False),
            })
        except Exception:
            continue
    return out


def load_review(filename: str) -> Optional[dict]:
    """读取一份历史记录（文件名需为纯文件名，防目录穿越）"""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    p = HISTORY_DIR / filename
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def clear_all() -> int:
    """清空全部历史记录，返回删除数量"""
    n = 0
    if HISTORY_DIR.exists():
        for f in HISTORY_DIR.glob("*.json"):
            f.unlink(missing_ok=True)
            n += 1
    return n
