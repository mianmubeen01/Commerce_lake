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


READER_ROLE = "commercelake_reader"


class ReaderNotConfigured(Exception):
    pass


def reader_engine_for(engine: Engine, password: str) -> Engine:
    """Same server and database as `engine`, but logged in as the read-only role.
    Built from the engine's URL, so tests automatically use the test database."""
    url = engine.url.set(username=READER_ROLE, password=password)
    # Small pool: the role has CONNECTION LIMIT 5 for the whole Postgres server.
    return create_engine(url, pool_pre_ping=True, pool_size=2, max_overflow=0)


@lru_cache
def get_reader_engine() -> Engine:
    password = get_settings().reader_password
    if password is None:
        raise ReaderNotConfigured("READER_PASSWORD is not set")
    return reader_engine_for(get_engine(), password.get_secret_value())


def get_session() -> Iterator[Session]:
    """FastAPI dependency: opens a session per request and always closes it."""
    session = sessionmaker(bind=get_engine())()
    try:
        yield session
    finally:
        session.close()
