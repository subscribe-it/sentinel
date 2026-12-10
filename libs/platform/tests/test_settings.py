from pathlib import Path

import pytest
from pydantic import ValidationError

from sentinel_platform.settings import ServiceSettings


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in (
        "ENV",
        "AUTH_OFF",
        "DEBUG",
        "KEYCLOAK_ISSUER",
        "KEYCLOAK_AUDIENCE",
        "DATABASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)  # no stray .env


def test_auth_off_rejected_in_prod(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "prod")
    monkeypatch.setenv("AUTH_OFF", "true")
    with pytest.raises(ValidationError, match="AUTH_OFF is allowed only"):
        ServiceSettings()


def test_auth_off_allowed_in_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "local")
    monkeypatch.setenv("AUTH_OFF", "true")
    assert ServiceSettings().AUTH_OFF is True


def test_prod_requires_keycloak_issuer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "prod")
    monkeypatch.setenv("KEYCLOAK_AUDIENCE", "sentinel")
    with pytest.raises(ValidationError, match="KEYCLOAK_ISSUER"):
        ServiceSettings()


def test_prod_with_keycloak_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "prod")
    monkeypatch.setenv("KEYCLOAK_ISSUER", "https://id.example.com/realms/s")
    monkeypatch.setenv("KEYCLOAK_AUDIENCE", "sentinel")
    assert ServiceSettings().ENV == "prod"


def test_debug_rejected_in_prod(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "prod")
    monkeypatch.setenv("KEYCLOAK_ISSUER", "https://id.example.com/realms/s")
    monkeypatch.setenv("KEYCLOAK_AUDIENCE", "sentinel")
    monkeypatch.setenv("DEBUG", "true")
    with pytest.raises(ValidationError, match="DEBUG must be False"):
        ServiceSettings()


def test_reads_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SERVICE_NAME", "api")
    monkeypatch.setenv("DB_POOL_SIZE", "11")
    settings = ServiceSettings()
    assert settings.SERVICE_NAME == "api"
    assert settings.DB_POOL_SIZE == 11


def test_reads_secrets_dir(tmp_path: Path) -> None:
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "DATABASE_URL").write_text("postgresql+asyncpg://u:p@h/db")
    settings = ServiceSettings(_secrets_dir=str(secrets))
    assert settings.DATABASE_URL is not None
    assert settings.DATABASE_URL.get_secret_value() == "postgresql+asyncpg://u:p@h/db"
    assert "p@h" not in repr(settings)
