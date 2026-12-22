from __future__ import annotations

import ssl
from collections.abc import AsyncIterator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import get_settings
from app.db.models import Base


def normalize_async_database_url(raw_url: str) -> tuple[str, dict]:
    """Normalize local SQLite and Neon/PostgreSQL URLs for SQLAlchemy async."""
    url = raw_url.strip()
    connect_args: dict = {}

    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://") and "+asyncpg" not in url:
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]

    if url.startswith("postgresql+asyncpg://"):
        parts = urlsplit(url)
        query_items = dict(parse_qsl(parts.query))
        sslmode = query_items.pop("sslmode", None) or query_items.pop("ssl", None)
        query_items.pop("channel_binding", None)
        if sslmode in {"require", "verify-ca", "verify-full", "true"}:
            connect_args["ssl"] = ssl.create_default_context()
        clean_query = urlencode(query_items)
        url = urlunsplit((parts.scheme, parts.netloc, parts.path, clean_query, parts.fragment))

    return url, connect_args


def create_engine_and_sessionmaker(
    database_url: str | None = None,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    settings = get_settings()
    target_url = database_url or settings.database_url
    normalized_url, connect_args = normalize_async_database_url(target_url)

    engine = create_async_engine(
        normalized_url,
        echo=False,
        future=True,
        connect_args=connect_args,
        pool_pre_ping=True,
    )
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    return engine, session_factory


engine, AsyncSessionLocal = create_engine_and_sessionmaker()


async def init_db(target_engine: AsyncEngine | None = None) -> None:
    eng = target_engine or engine
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_db() -> AsyncIterator[AsyncSession]:
    async with AsyncSessionLocal() as session:
        yield session
