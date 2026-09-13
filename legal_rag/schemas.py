# -*- coding: utf-8 -*-
"""RAG 模块共用 Pydantic 数据模型。"""
from typing import List, Optional
from pydantic import BaseModel, Field


class LawChunk(BaseModel):
    """法条知识块：分块时附带元数据（法条编号、章节）。"""
    chunk_id: str
    law_name: str = Field(..., description="法律名称，如《中华人民共和国民法典》")
    article_no: str = Field(..., description="法条编号，如 第五百零九条")
    chapter: str = Field(default="", description="所属章节")
    text: str = Field(..., description="法条原文")
    source: str = Field(default="knowledge_base", description="来源：知识库/判例")
    metadata: dict = Field(default_factory=dict)


class RetrievedEvidence(BaseModel):
    """检索证据（留存用于溯源与Guard校验）"""
    law_name: str
    article_no: str
    chapter: str = ""
    text: str
    score: float = 0.0
    search_type: str = "hybrid"  # bm25 / faiss / hybrid / rerank
    agent_domain: str = ""                # 入库时绑定的主责Agent
    scenario_tags: List[str] = Field(default_factory=list)  # 适用场景标签
    revision: str = ""                    # 修订版本
    effective_date: str = ""              # 生效日期
    status: str = Field(default="现行有效", description="有效状态：现行有效/已废止等")


class RetrievalResult(BaseModel):
    """一次检索的完整结果。没有检索到内容返回空证据列表，严禁虚构法条。"""
    query: str
    evidences: List[RetrievedEvidence] = Field(default_factory=list)
    empty_reason: Optional[str] = Field(default=None, description="为空时的说明，如：知识库尚未导入相关法律")
