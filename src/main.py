"""
Main application entry point for Astra Gateway.

This module initializes the FastAPI application and sets up the core
routing and middleware configuration.
"""

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.core.logging_config import configure_logging, get_logger

try:
    from importlib.metadata import version as _get_version

    __version__ = _get_version("astra-gateway")
except Exception:
    __version__ = "0.0.0-dev"

# 初始化结构化日志（必须在所有 getLogger 调用之前）
configure_logging()
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager for startup and shutdown events."""
    # Startup
    logger.info("Starting Astra Gateway...")
    # TD-14: fail-fast if ADMIN_TOKEN is missing or weak
    from src.core.auth import validate_admin_token_at_startup

    validate_admin_token_at_startup()
    # 初始化 SenderService（DB 优先，config fallback）
    from src.services.sender_service import get_sender_service

    sender = get_sender_service()
    sender.initialize()
    logger.info(f"SenderService initialized, {len(sender._senders)} bots registered")
    yield
    # Shutdown
    logger.info("Shutting down Astra Gateway...")
    # TODO: Cleanup connections, close resources


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(
        title="Astra Gateway",
        description="Multi-channel message gateway with API and MCP interfaces",
        version=__version__,
        lifespan=lifespan,
    )

    # Configure CORS
    # 生产环境可通过 CORS_ORIGINS 环境变量配置，多个 origin 用逗号分隔
    default_origins = ["http://localhost:3000", "http://localhost:8000"]
    cors_origins_env = os.getenv("CORS_ORIGINS")
    allow_origins = cors_origins_env.split(",") if cors_origins_env else default_origins
    # 去除空白字符
    allow_origins = [origin.strip() for origin in allow_origins]

    default_methods = ["GET", "POST", "PUT", "DELETE", "OPTIONS"]
    cors_methods_env = os.getenv("CORS_METHODS")
    allow_methods = (
        [m.strip() for m in cors_methods_env.split(",")]
        if cors_methods_env
        else default_methods
    )

    default_headers = ["Authorization", "Content-Type", "X-API-Key", "X-API-Secret"]
    cors_headers_env = os.getenv("CORS_HEADERS")
    allow_headers = (
        [h.strip() for h in cors_headers_env.split(",")]
        if cors_headers_env
        else default_headers
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=True,
        allow_methods=allow_methods,
        allow_headers=allow_headers,
    )

    # Register routers
    from src.api.v1 import api_v1_router
    from src.api.v1.chat_bridge import router as chat_bridge_router

    app.include_router(api_v1_router, prefix="/api")
    # chat 桥接挂根路径：AIService 路线 baseUrl + /chat/completions 拼接约定
    app.include_router(chat_bridge_router)

    @app.get("/")
    async def root():
        return {
            "message": "Welcome to Astra Gateway",
            "version": __version__,
            "status": "running",
        }

    @app.get("/health")
    async def health_check():
        from src.core.health import run_health_checks

        result = run_health_checks()
        return {
            **result,
            "service": "astra-gateway",
            "version": __version__,
        }

    return app


app = create_app()


def main():
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser(description="Astra Gateway Service")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host")
    parser.add_argument("--port", type=int, default=8000, help="Bind port")
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload")
    args = parser.parse_args()

    # When installed as a package, it's run via the console script. We must point
    # uvicorn to the module string "main:app". We drop the "src." prefix relative
    # to how Python packages resolve installation paths.
    uvicorn.run("main:app", host=args.host, port=args.port, reload=args.reload)


if __name__ == "__main__":
    main()
