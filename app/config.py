import os
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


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


def load_settings() -> Settings:
    """Load the repo's dotenv on a laptop and only process settings on BTP."""
    env_file = Path(__file__).resolve().parents[1] / ".env"
    return Settings(_env_file=None if os.getenv("APP_ENV") == "cloud" else env_file)
