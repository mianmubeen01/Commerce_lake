"""Alembic runtime: connects to our database and applies migrations."""

from alembic import context
from sqlalchemy import create_engine, pool

from commercelake.core.config import get_settings
from commercelake.core.models import Base

target_metadata = Base.metadata

VERSION_TABLE_SCHEMA = "meta"
MANAGED_SCHEMAS = {"meta", "raw", "quarantine", "staging", "warehouse"}


def include_object(obj, name, type_, reflected, compare_to):
    if type_ == "table":
        if obj.schema not in MANAGED_SCHEMAS:
            return False
        if name == "alembic_version":
            return False
    return True


def database_url() -> str:
    return context.get_x_argument(as_dictionary=True).get("db_url") or get_settings().database_url


def run_migrations_offline() -> None:
    """`alembic upgrade head --sql` prints the SQL instead of running it."""
    context.configure(
        url=database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        include_schemas=True,
        include_object=include_object,
        version_table_schema=VERSION_TABLE_SCHEMA,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        connection.exec_driver_sql("CREATE SCHEMA IF NOT EXISTS meta")
        connection.commit()
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_schemas=True,
            include_object=include_object,
            version_table_schema=VERSION_TABLE_SCHEMA,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
