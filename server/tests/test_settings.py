from pathlib import Path

import pytest
from pydantic import ValidationError

from app.settings import Settings


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "OPENDONG_DATABASE_URL",
        "OPENDONG_DATABASE_URL_FILE",
        "OPENDONG_ENV_FILE",
        "OPENDONG_DEBUG",
    ):
        monkeypatch.delenv(key, raising=False)


def test_value_from_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    secret = tmp_path / "db_url"
    secret.write_text("postgresql://u:p@127.0.0.1/db\n")
    monkeypatch.setenv("OPENDONG_DATABASE_URL_FILE", str(secret))
    settings = Settings()
    assert settings.database_url.get_secret_value() == "postgresql://u:p@127.0.0.1/db"
    assert "p@" not in repr(settings)  # secret is masked


def test_env_var_beats_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    secret = tmp_path / "db_url"
    secret.write_text("postgresql://from-file")
    monkeypatch.setenv("OPENDONG_DATABASE_URL_FILE", str(secret))
    monkeypatch.setenv("OPENDONG_DATABASE_URL", "postgresql://from-env")
    assert Settings().database_url.get_secret_value() == "postgresql://from-env"


def test_missing_database_url_raises() -> None:
    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize("content", ["", "\n", "   \n"])
def test_empty_file_value_rejected(
    content: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = tmp_path / "db_url"
    secret.write_text(content)
    monkeypatch.setenv("OPENDONG_DATABASE_URL_FILE", str(secret))
    with pytest.raises(ValidationError, match="database_url") as info:
        Settings()
    assert "must not be empty" in str(info.value)


def test_empty_env_value_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENDONG_DATABASE_URL", "  ")
    with pytest.raises(ValidationError, match="database_url"):
        Settings()


def test_dotenv_only_when_named_explicitly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("OPENDONG_DATABASE_URL=postgresql://from-dotenv\n")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValidationError):  # a .env in the cwd is ignored
        Settings()
    monkeypatch.setenv("OPENDONG_ENV_FILE", str(env_file))
    assert Settings().database_url.get_secret_value() == "postgresql://from-dotenv"
