"""read-only role for the API's SQL endpoint

Creates the login role commercelake_reader. It can only SELECT from the
staging and warehouse schemas: no meta, raw (personal data) or quarantine,
no writes, no server files, and every query stops after 5 seconds.

Why a separate role: the app's own user is a superuser in the Postgres
image. A superuser in "read-only mode" can still read server files and raw
data, and SET ROLE can be undone with set_config(). A role that simply has
no rights cannot be talked out of them.

Roles belong to the whole Postgres server (not one database), so this
migration is safe to run more than once: on the main AND the test database.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from commercelake.core.config import get_settings

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE = "commercelake_reader"
SCHEMAS = "staging, warehouse"


def upgrade() -> None:
    password = get_settings().reader_password
    if password is None or not password.get_secret_value():
        raise RuntimeError(
            "READER_PASSWORD is not set. Add it to .env (see .env.example), then run "
            "the migration again.")

    op.get_bind().execute(sa.text("SELECT set_config('commercelake.reader_password', :pw, true)"),
                          {"pw": password.get_secret_value()})
    op.execute(f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}') THEN
                EXECUTE format('CREATE ROLE {ROLE} LOGIN PASSWORD %L',
                               current_setting('commercelake.reader_password'));
            ELSE
                EXECUTE format('ALTER ROLE {ROLE} LOGIN PASSWORD %L',
                               current_setting('commercelake.reader_password'));
            END IF;
        END $$
    """)
    op.execute(f"ALTER ROLE {ROLE} NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
               "CONNECTION LIMIT 5")
    op.execute(f"ALTER ROLE {ROLE} SET default_transaction_read_only = on")
    op.execute(f"ALTER ROLE {ROLE} SET statement_timeout = '5s'")

    op.execute("CREATE SCHEMA IF NOT EXISTS staging")
    op.execute("CREATE SCHEMA IF NOT EXISTS warehouse")
    op.execute(f"GRANT USAGE ON SCHEMA {SCHEMAS} TO {ROLE}")
    op.execute(f"GRANT SELECT ON ALL TABLES IN SCHEMA {SCHEMAS} TO {ROLE}")
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA {SCHEMAS} GRANT SELECT ON TABLES TO {ROLE}")
    
    op.execute("""
        DO $$
        BEGIN
            EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
        END $$
    """)


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            EXECUTE format('GRANT TEMPORARY ON DATABASE %I TO PUBLIC', current_database());
        END $$
    """)
    # DROP OWNED removes this database's grants (incl. default privileges).
    op.execute(f"DROP OWNED BY {ROLE}")
    # The role may still be used by the other database (main vs test): then keep it.
    op.execute(f"""
        DO $$
        BEGIN
            DROP ROLE IF EXISTS {ROLE};
        EXCEPTION WHEN dependent_objects_still_exist THEN
            RAISE NOTICE '{ROLE} is still used by another database, so it was kept';
        END $$
    """)
