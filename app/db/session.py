"""Engines are created lazily: nothing connects at import, and an RQ work-horse (forked per job) builds its own pool."""
from functools import cache

from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.config import settings


@cache
def get_async_sessionmaker() -> async_sessionmaker:
    url = settings.db_url.replace("+psycopg", "+asyncpg")
    return async_sessionmaker(create_async_engine(url, pool_pre_ping=True), expire_on_commit=False)


@cache
def get_sync_sessionmaker() -> sessionmaker:
    url = settings.db_url.replace("+asyncpg", "+psycopg")
    return sessionmaker(create_engine(url, pool_pre_ping=True), expire_on_commit=False)
