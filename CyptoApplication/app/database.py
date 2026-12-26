from collections.abc import AsyncGenerator
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings

settings = get_settings()


def make_engine(url: str) -> AsyncEngine:
    if url.startswith("sqlite"):
        return create_async_engine(
            url, pool_pre_ping=True, connect_args={"check_same_thread": False}
        )
    # Shared MySQL hosts close idle connections after a short time. Checking each one before
    # use replaces a closed connection instead of failing the request that got it.
    engine = create_async_engine(url, pool_pre_ping=True, pool_recycle=280)
    if engine.dialect.driver == "aiomysql":
        # SQLAlchemy calls ping() without arguments for newer PyMySQL versions, but its own
        # aiomysql adapter still requires `reconnect`.
        def do_ping(dbapi_connection) -> bool:
            dbapi_connection.ping(False)
            return True

        engine.sync_engine.dialect.do_ping = do_ping
    return engine


engine = make_engine(settings.DATABASE_URL)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def init_db() -> None:
    # Ensure all models are imported before metadata.create_all
    from app import models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
