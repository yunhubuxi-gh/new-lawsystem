# -*- coding: utf-8 -*-
"""中小企业合同智能审查系统 · 后端应用包。

目录职责（对应《改造实施方案》第五章 5.1 节）：
    core/       配置、安全、日志、异常、统一响应、依赖注入
    db/         引擎、会话、基类、初始化
    models/     16 张表的 ORM 模型
    schemas/    Pydantic 请求/响应模型
    api/v1/     REST 路由（统一前缀 /api/v1）
    services/   业务编排层
    agents/     多智能体（兼容层，复用项目根 multi_agents 的算法实现）
    rag/        检索增强（兼容层，复用项目根 legal_rag 的算法实现）
    parsers/    文档解析（兼容层，复用项目根 document_parse）
    workers/    Celery 应用与异步任务
"""

__version__ = "1.0.0"
