import json
import os
from functools import cached_property
from pathlib import Path
from typing import Literal, Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL, make_url
from sqlalchemy.exc import ArgumentError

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
    postgres_service_name: str = "shipment-postgres"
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
            # Resolve at startup so bad bindings also fail before an Alembic task runs.
            self.cloud_database_url
        return self

    @cached_property
    def cloud_database_url(self) -> URL:
        explicit = self.database_url and self.database_url.get_secret_value().strip()
        source = "DATABASE_URL" if explicit else "VCAP_SERVICES"
        try:
            if explicit:
                url = make_url(explicit)
            else:
                url = _binding_url(self.vcap_services, self.postgres_service_name)
            if (
                url.drivername not in {"postgres", "postgresql", "postgresql+psycopg"}
                or not url.host
                or not url.database
                or (url.port is not None and not 1 <= url.port <= 65535)
                or (not explicit and not (url.username and url.password))
            ):
                raise ValueError
            mode = url.query.get("sslmode", "require")
            if mode not in ("require", "verify-ca", "verify-full"):
                raise ValueError
            return url.set(drivername="postgresql+psycopg").update_query_dict({"sslmode": mode})
        except (ArgumentError, KeyError, TypeError, ValueError):
            raise ValueError(
                f"Invalid cloud PostgreSQL configuration in {source}. Supply a TLS "
                "DATABASE_URL or the named PostgreSQL binding in VCAP_SERVICES"
            ) from None


def _binding_url(value: SecretStr | None, name: str) -> URL:
    services = json.loads(value.get_secret_value()) if value else None
    if not isinstance(services, dict) or not name.strip():
        raise ValueError
    matches = [
        binding
        for bindings in services.values()
        if isinstance(bindings, list)
        for binding in bindings
        if isinstance(binding, dict) and binding.get("name") == name
    ]
    if len(matches) != 1 or not isinstance(matches[0].get("credentials"), dict):
        raise ValueError
    credentials = matches[0]["credentials"]
    tls = {
        key: credentials[key]
        for key in ("sslmode", "sslrootcert", "sslcert", "sslkey")
        if key in credentials
    }
    if "uri" in credentials:
        if not isinstance(credentials["uri"], str):
            raise ValueError
        url = make_url(credentials["uri"])
        if any(key in url.query and url.query[key] != val for key, val in tls.items()):
            raise ValueError
        return url.update_query_dict(tls)
    host = credentials.get("hostname") or credentials.get("host")
    user = credentials.get("username") or credentials.get("user")
    password = credentials["password"]
    database = credentials["dbname"]
    if not all(isinstance(v, str) and v.strip() for v in (host, user, password, database)):
        raise ValueError
    port = str(credentials["port"])
    if not port.isdecimal():
        raise ValueError
    return URL.create("postgresql+psycopg", user, password, host, int(port), database, query=tls)


def load_settings() -> Settings:
    """Load the repo's dotenv on a laptop and only process settings on BTP."""
    if os.getenv("APP_ENV") == "cloud":
        return Settings(_env_file=None)
    settings = Settings(_env_file=DOTENV_PATH)
    if settings.app_env == "cloud":
        raise ValueError("Set APP_ENV=cloud in the process environment")
    return settings
