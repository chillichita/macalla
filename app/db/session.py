"""Engines are created lazily: nothing connects at import, and an RQ work-horse (forked per job) builds its own pool."""
from functools import cache

from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.config import settings


def with_driver(url: str | URL, driver: str) -> URL:
    """One DB_URL setting, any driver: the API uses asyncpg, the worker and Alembic use psycopg."""
    return make_url(url).set(drivername=f"postgresql+{driver}")


@cache
def get_async_sessionmaker() -> async_sessionmaker:
    return async_sessionmaker(create_async_engine(with_driver(settings.db_url, "asyncpg"), pool_pre_ping=True), expire_on_commit=False)


@cache
def get_sync_sessionmaker() -> sessionmaker:
    return sessionmaker(create_engine(with_driver(settings.db_url, "psycopg"), pool_pre_ping=True), expire_on_commit=False)
