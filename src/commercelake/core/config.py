"""All settings in one place, read from environment variables (or the .env file).

Every other module imports `settings` from here instead of calling os.getenv().
"""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    postgres_user: str
    postgres_password: SecretStr  # SecretStr prints as '**********' in logs
    postgres_db: str = "commercelake"
    postgres_host: str = "localhost"
    postgres_port: int = 5432

    # Password of the read-only database role used by the API's SQL endpoint
    # (created by migration 0005). Not needed by the pipeline itself.
    reader_password: SecretStr | None = None

    app_env: str = "local"
    log_level: str = "INFO"

    # Notification Service (core/alerts.py). "log" = write alerts to the app log (the
    # mock channel); "webhook" = also POST them as JSON to ALERT_WEBHOOK_URL.
    alert_channel: str = "log"
    alert_webhook_url: str | None = None
    # Freshness threshold used by the scheduler and the stale-data alerts.
    freshness_max_age_hours: float = 24
    # A run still "running" after this long was interrupted (process restarted).
    stuck_run_minutes: int = 60

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg://{self.postgres_user}:"
            f"{self.postgres_password.get_secret_value()}@"
            f"{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache
def get_settings() -> Settings:
    """Read settings once and reuse them (lru_cache = remember the result)."""
    return Settings()


class ApiSettings(BaseSettings):
    """API-only settings. Separate from Settings so the API's auth and CORS never
    need the database settings (and unit tests can import the app without them)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    jwt_secret: SecretStr | None = None
    access_token_minutes: int = 15
    refresh_token_days: int = 7
    # Send the refresh cookie only over HTTPS. Must be true in production;
    # false only for http://localhost.
    cookie_secure: bool = False
    frontend_origin: str = "http://localhost:3001"


@lru_cache
def get_api_settings() -> ApiSettings:
    return ApiSettings()
