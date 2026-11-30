"""
API v1 Router
"""

from fastapi import APIRouter

from . import bots, consumers, gateway, messages, parent_media, watchdog

api_v1_router = APIRouter(prefix="/v1")

# 注册各个模块的路由
api_v1_router.include_router(consumers.router, prefix="/consumers", tags=["consumers"])
api_v1_router.include_router(gateway.router, prefix="/gateway", tags=["gateway"])
api_v1_router.include_router(messages.router, prefix="/messages", tags=["messages"])
api_v1_router.include_router(watchdog.router, tags=["watchdog"])
api_v1_router.include_router(bots.router, tags=["bots"])
api_v1_router.include_router(parent_media.router, tags=["parent-media"])
