"""Settings from env and Docker secrets; refuses to start with auth off outside local."""

import os
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_secrets_dir() -> str | None:
    path = os.environ.get("SETTINGS_SECRETS_DIR", "/run/secrets")
    return path if Path(path).is_dir() else None


class ServiceSettings(BaseSettings):
    """Common service config; services subclass it to add their own fields."""

    model_config = SettingsConfigDict(
        case_sensitive=True,
        extra="ignore",
        env_file=".env",
        secrets_dir=_default_secrets_dir(),
    )

    ENV: Literal["local", "test", "dev", "prod"] = "local"
    SERVICE_NAME: str = "sentinel"
    VERSION: str = "0.0.0"
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"
    JSON_LOG: bool = True

    DATABASE_URL: SecretStr | None = None
    DB_POOL_SIZE: int = Field(default=5, ge=1)
    DB_MAX_OVERFLOW: int = Field(default=5, ge=0)
    DB_POOL_TIMEOUT_S: float = 10

    AUTH_OFF: bool = False
    KEYCLOAK_ISSUER: str | None = None
    KEYCLOAK_AUDIENCE: str | None = None
    KEYCLOAK_JWKS_URL: str | None = None
    JWKS_CACHE_SECONDS: int = 300

    CORS_ENABLED: bool = False
    CORS_ORIGINS: list[str] = Field(default_factory=list)
    HTTP_TIMEOUT_S: float = 10

    @model_validator(mode="after")
    def _check_environment(self) -> Self:
        if self.AUTH_OFF and self.ENV not in {"local", "test"}:
            raise ValueError("AUTH_OFF is allowed only in local/test")
        if not self.AUTH_OFF and self.ENV in {"dev", "prod"}:
            for name in ("KEYCLOAK_ISSUER", "KEYCLOAK_AUDIENCE"):
                if not getattr(self, name):
                    raise ValueError(f"{name} is required when auth is enabled in {self.ENV}")
        if self.ENV == "prod" and self.DEBUG:
            raise ValueError("DEBUG must be False in prod")
        return self
