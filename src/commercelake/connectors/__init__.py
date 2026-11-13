"""Connector settings + a factory that builds the right connector for a source.

Settings are checked with Pydantic when a source is registered (UC-01), so
bad settings are rejected up front, not halfway through a pipeline run.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from commercelake.connectors.api_connector import ApiConnector
from commercelake.connectors.base import (
    AuthenticationFailed,
    Batch,
    ConnectionResult,
    Connector,
    ConnectorError,
    SourceUnavailable,
)
from commercelake.connectors.csv_connector import CsvConnector

__all__ = [
    "AuthenticationFailed", "Batch", "ConnectionResult", "Connector", "ConnectorError",
    "SourceUnavailable", "CsvConnector", "ApiConnector", "build_connector",
    "validate_config", "CONFIG_MODELS",
]


class CsvConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")  # unknown keys = typo = error

    path: str = Field(min_length=1)
    batch_size: int = Field(default=1000, ge=1, le=100_000)


class ApiConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(pattern=r"^https?://")
    # The NAME of the environment variable that holds the key, never the key itself.
    api_key_env: str = Field(pattern=r"^[A-Z][A-Z0-9_]*$")
    page_size: int = Field(default=500, ge=1, le=1000)
    timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    max_attempts: int = Field(default=3, ge=1, le=10)

    @field_validator("base_url")
    @classmethod
    def no_credentials_in_url(cls, value: str) -> str:
        if "@" in value.split("//", 1)[1].split("/", 1)[0]:
            raise ValueError("Do not put credentials in the URL; use api_key_env")
        return value


CONFIG_MODELS: dict[str, type[BaseModel]] = {"csv": CsvConfig, "api": ApiConfig}


def validate_config(source_type: str, config: dict[str, Any]) -> dict[str, Any]:
    """Return the checked config with defaults filled in. Raises ValueError if invalid."""
    model = CONFIG_MODELS.get(source_type)
    if model is None:
        raise ValueError(f"Unknown source type '{source_type}'. Use: {', '.join(CONFIG_MODELS)}")
    return model.model_validate(config).model_dump()


def build_connector(source_type: str, config: dict[str, Any]) -> Connector:
    checked = validate_config(source_type, config)
    if source_type == "csv":
        return CsvConnector(**checked)
    return ApiConnector(**checked)
