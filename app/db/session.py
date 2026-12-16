from functools import cache

from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.config import settings


def with_driver(url: str | URL, driver: str) -> URL:
    return make_url(url).set(drivername=f"postgresql+{driver}")


# Engines are built lazily: nothing connects at import, and each forked RQ work-horse gets its own pool.
@cache
def get_async_sessionmaker() -> async_sessionmaker:
    return async_sessionmaker(create_async_engine(
        # JIT compiling costs more than it saves on these short queries.
        with_driver(settings.db_url, "asyncpg"), pool_pre_ping=True, hide_parameters=True,
        connect_args={"server_settings": {"jit": "off"}}), expire_on_commit=False)


@cache
def get_sync_sessionmaker() -> sessionmaker:
    return sessionmaker(create_engine(with_driver(settings.db_url, "psycopg"), pool_pre_ping=True, hide_parameters=True), expire_on_commit=False)
