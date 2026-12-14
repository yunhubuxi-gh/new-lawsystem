# -*- coding: utf-8 -*-
"""API v1 路由汇总。新增模块在此处 include 一次即可，避免 main.py 越写越长。"""
from fastapi import APIRouter

from app.api.v1 import assist, auth, knowledge, review, system

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(review.router)
api_router.include_router(assist.router)
api_router.include_router(knowledge.router)
api_router.include_router(system.router)

__all__ = ["api_router"]
