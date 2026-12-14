# -*- coding: utf-8 -*-
"""路径引导。

本工程采用「渐进式重构（Strangler Pattern）」：
原有 multi_agents / legal_rag / document_parse / config.py 一律**不移动、不修改**，
仍留在项目根目录；backend/app 下的 agents / rag / parsers 是兼容层，
按新架构的包路径（app.agents.xxx）重新导出原有实现。

这样做的两个好处：
1. 存量算法代码零改动，现有测试与 Streamlit 前端继续可用，改造过程不会"整好一处崩一片"；
2. 新架构的 import 路径立刻成立，论文可按 app/agents、app/rag 描述结构。

本模块的唯一职责：把项目根目录放进 sys.path，让兼容层能 import 到 multi_agents 等包。
"""
from __future__ import annotations

import sys
from pathlib import Path

# backend/app/core/paths.py -> backend/app/core -> backend/app -> backend -> 项目根
PROJECT_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = PROJECT_ROOT / "backend"


def ensure_project_root_on_path() -> Path:
    """把项目根目录加入 sys.path（幂等）。返回项目根路径。"""
    p = str(PROJECT_ROOT)
    if p not in sys.path:
        sys.path.insert(0, p)
    return PROJECT_ROOT
