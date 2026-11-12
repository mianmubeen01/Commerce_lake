"""Database connection. One engine for the whole app."""

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from commercelake.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    # pool_pre_ping: test a connection before using it, so a restarted
    # database does not cause "connection closed" errors.
    return create_engine(get_settings().database_url, pool_pre_ping=True)


def get_session() -> Iterator[Session]:
    """FastAPI dependency: opens a session per request and always closes it."""
    session = sessionmaker(bind=get_engine())()
    try:
        yield session
    finally:
        session.close()
