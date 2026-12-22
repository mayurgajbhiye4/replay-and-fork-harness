from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.runs import router as runs_router
from app.config import get_settings
from app.db.session import AsyncSessionLocal, init_db
from app.examples import register_all_example_agents
from app.harness.engine import HarnessEngine
from app.harness.forker import RunForker

settings = get_settings()
logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    register_all_example_agents()
    await init_db()
    if not hasattr(app.state, "session_factory"):
        app.state.session_factory = AsyncSessionLocal
    if not hasattr(app.state, "harness_engine"):
        engine = HarnessEngine(session_factory=app.state.session_factory)
        app.state.harness_engine = engine
        app.state.run_forker = RunForker(
            session_factory=app.state.session_factory,
            engine=engine,
        )
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="Replay & Fork Harness API",
        version="0.1.0",
        description=(
            "Immutable append-only agent execution harness with zero-token prefix replay, "
            "live SSE branching, and sub-second Gemini Decision 2 inline guardrails."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list + ["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(runs_router)

    @app.get("/")
    async def root() -> dict[str, str]:
        return {
            "service": "Replay & Fork Harness",
            "docs": "/docs",
            "health": "/api/health",
        }

    return app


app = create_app()
