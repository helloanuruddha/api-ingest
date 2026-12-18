"""Service-wide settings, loaded from environment variables (prefix ``APP_``) and an optional ``.env``.

Plugins do *not* add fields here. Each plugin declares its own settings model (see
``api_ingest.framework.plugin.PluginSettings``), so the core never needs to know about a product.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

Environment = Literal["local", "test", "dev", "staging", "prod"]


def _split_csv(value: object) -> object:
    """Allow list settings to be given as ``a,b,c`` in env vars (the natural format in K8s manifests)."""
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="APP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Service -------------------------------------------------------------------------------------- #
    service_name: str = "api-ingest"
    environment: Environment = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["json", "console"] = "json"
    docs_enabled: bool = Field(default=True, description="Expose /docs and /openapi.json.")
    host: str = "0.0.0.0"  # noqa: S104 - binding all interfaces is required inside a container
    port: int = Field(default=8000, ge=1, le=65535)

    # --- Security ------------------------------------------------------------------------------------- #
    api_keys: Annotated[list[SecretStr], NoDecode] = Field(
        default_factory=list,
        description="Accepted values for the X-API-Key header. Empty disables authentication.",
    )

    # --- Plugins -------------------------------------------------------------------------------------- #
    enabled_plugins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["*"],
        description="Plugin names to load, or '*' for every discovered plugin.",
    )

    # --- Outbound HTTP (defaults; a plugin may override its own) --------------------------------------- #
    http_timeout_seconds: float = Field(default=10.0, gt=0)
    http_max_retries: int = Field(default=3, ge=0, le=10)
    http_max_connections: int = Field(default=50, ge=1)

    # --- Cache ---------------------------------------------------------------------------------------- #
    cache_backend: Literal["memory", "redis"] = "memory"
    cache_default_ttl_seconds: int = Field(default=300, ge=0)
    cache_max_entries: int = Field(default=10_000, ge=1, description="In-memory backend only.")
    redis_url: SecretStr | None = None

    @field_validator("api_keys", "enabled_plugins", mode="before")
    @classmethod
    def _parse_csv(cls, value: object) -> object:
        return _split_csv(value)

    @field_validator("redis_url")
    @classmethod
    def _redis_url_scheme(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith(("redis://", "rediss://")):
            raise ValueError("redis_url must start with redis:// or rediss://")
        return value

    @property
    def auth_enabled(self) -> bool:
        return bool(self.api_keys)

    def plugin_enabled(self, name: str) -> bool:
        return "*" in self.enabled_plugins or name in self.enabled_plugins


@lru_cache
def get_settings() -> Settings:
    """Process-wide settings singleton. Tests build their own ``Settings`` and pass it to ``create_app``."""
    return Settings()
