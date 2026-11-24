"""Application settings: environment variables or ``*_FILE`` secret files only."""

import os
from pathlib import Path
from typing import Any

from pydantic import SecretStr, field_validator
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

ENV_PREFIX = "OPENDONG_"


class FileSecretsSource(PydanticBaseSettingsSource):
    """Reads ``OPENDONG_<NAME>_FILE`` and uses the file content as the value of ``<name>``."""

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        return None, field_name, False  # unused: __call__ does the work

    def __call__(self) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for name in self.settings_cls.model_fields:
            path = os.environ.get(f"{ENV_PREFIX}{name.upper()}_FILE")
            if path:
                values[name] = Path(path).read_text(encoding="utf-8").strip()
        return values


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix=ENV_PREFIX, extra="ignore")

    # Connection used by the running API: the non-owner role `opendong_app`.
    database_url: SecretStr
    # Connection used by Alembic: the schema owner `opendong_owner`. Optional at runtime.
    migration_database_url: SecretStr | None = None
    debug: bool = False

    @field_validator("database_url")
    @classmethod
    def _database_url_not_empty(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("must not be empty")  # never echo the value
        return value

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        sources: list[PydanticBaseSettingsSource] = [
            init_settings,
            env_settings,
            FileSecretsSource(settings_cls),
        ]
        # A .env file is read only when the operator names it explicitly.
        env_file = os.environ.get(f"{ENV_PREFIX}ENV_FILE")
        if env_file:
            sources.append(DotEnvSettingsSource(settings_cls, env_file=env_file))
        return tuple(sources)
