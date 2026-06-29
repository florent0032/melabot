"""FastAPI 应用工厂。"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger

from .config import ensure_dirs, get_settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_dirs()
    # 预热单例（建表 / 播种配置）
    from .services.user_service import get_user_service
    from .services.provider_registry import get_registry
    from .services.usage_service import get_usage_service

    get_user_service()
    get_registry()
    get_usage_service()
    logger.info("MelaBot server 启动完成。")
    yield
    logger.info("MelaBot server 关闭。")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="MelaBot API",
        version="0.1.0",
        description="MelaBot —— Mela Mela! Agent 控制台后端",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    from .routers import (
        auth,
        chat,
        corpus,
        filesystem,
        kb,
        mcp,
        memory,
        meta,
        platforms,
        plugins,
        providers,
        sessions,
        skills,
        tools,
        usage,
    )

    for module in (
        meta,
        auth,
        providers,
        sessions,
        chat,
        usage,
        tools,
        mcp,
        kb,
        corpus,
        filesystem,
        skills,
        memory,
        plugins,
        platforms,
    ):
        app.include_router(module.router)

    return app


app = create_app()
