import json
import os
from pathlib import Path
from typing import Any, Literal, Self
from urllib.parse import urlsplit

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DOTENV_PATH = Path(__file__).resolve().parents[1] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True
    )

    app_env: Literal["local", "test", "cloud"] = "local"
    llm_provider: Literal["fake", "deepseek", "openai"] = "fake"
    llm_model: str = ""
    deepseek_api_key: SecretStr = SecretStr("")
    openai_api_key: SecretStr = SecretStr("")
    reviewer_api_key: SecretStr = SecretStr("")
    reviewer_id: str = ""
    database_url: SecretStr | None = None
    vcap_services: SecretStr | None = None

    @model_validator(mode="after")
    def validate_startup_settings(self) -> Self:
        provider_keys = {"deepseek": self.deepseek_api_key, "openai": self.openai_api_key}
        if self.llm_provider in provider_keys:
            if not provider_keys[self.llm_provider].get_secret_value().strip():
                raise ValueError(f"{self.llm_provider.upper()}_API_KEY is required")
            if not self.llm_model.strip():
                raise ValueError("LLM_MODEL is required for a live provider")

        if self.app_env == "cloud":
            if not self.reviewer_api_key.get_secret_value().strip():
                raise ValueError("Cloud mode requires REVIEWER_API_KEY")
            if not self.reviewer_id.strip():
                raise ValueError("Cloud mode requires REVIEWER_ID")
            if self.database_url and self.database_url.get_secret_value().strip():
                if not _is_postgres_url(self.database_url.get_secret_value()):
                    raise ValueError("DATABASE_URL must be a postgresql+psycopg URL in cloud mode")
            elif not postgres_bindings(self.vcap_services):
                raise ValueError(
                    "Cloud mode requires DATABASE_URL or a PostgreSQL binding in VCAP_SERVICES"
                )
        return self


def _is_postgres_url(value: str) -> bool:
    try:
        url = urlsplit(value)
        return (
            url.scheme == "postgresql+psycopg"
            and bool(url.hostname)
            and bool(url.path.strip("/"))
            and url.port != 0
        )
    except ValueError:
        return False


def postgres_bindings(value: SecretStr | None) -> list[dict[str, Any]]:
    if not value:
        return []
    try:
        services = json.loads(value.get_secret_value())
    except ValueError:
        return []
    if not isinstance(services, dict):
        return []
    return [
        binding["credentials"]
        for label, bindings in services.items()
        if "postgres" in label.lower() and isinstance(bindings, list)
        for binding in bindings
        if isinstance(binding, dict)
        and isinstance(binding.get("credentials"), dict)
        and binding["credentials"]
    ]


def load_settings() -> Settings:
    """Load the repo's dotenv on a laptop and only process settings on BTP."""
    if os.getenv("APP_ENV") == "cloud":
        return Settings(_env_file=None)
    settings = Settings(_env_file=DOTENV_PATH)
    if settings.app_env == "cloud":
        raise ValueError("Set APP_ENV=cloud in the process environment")
    return settings
