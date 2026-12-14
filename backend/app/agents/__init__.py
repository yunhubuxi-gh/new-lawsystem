# -*- coding: utf-8 -*-
"""多智能体兼容层。

原实现位于项目根 ``multi_agents/``，本包按新架构路径 ``app.agents.*`` 重新导出，
**不做任何算法改动**——这是《改造实施方案》1.3 节"三保留"的落地方式：
检索融合、智能体编排、Guard 双通道防幻觉三块核心资产原封不动保留。

对外推荐用法：
    from app.agents import RouterAgent, FinalOutput
"""
from app.core.paths import ensure_project_root_on_path

ensure_project_root_on_path()

from multi_agents.router_agent import RouterAgent  # noqa: E402
from multi_agents.schemas import FinalOutput, GuardCheckResult  # noqa: E402

__all__ = ["RouterAgent", "FinalOutput", "GuardCheckResult"]
