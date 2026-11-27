from dotenv import dotenv_values

from app import cli


def test_initialize_partial_settings_twice(monkeypatch, tmp_path):
    settings = tmp_path / ".env"
    settings.write_text("# local choices\nllm_provider=deepseek\nREVIEWER_API_KEY=''\n")
    template = tmp_path / ".env.example"
    template.write_bytes(cli.DOTENV_PATH.with_name(".env.example").read_bytes())
    monkeypatch.setattr(cli, "DOTENV_PATH", settings)
    cli.init_demo_settings()
    first = settings.read_bytes()
    values = dotenv_values(settings)
    assert values["REVIEWER_API_KEY"]
    assert values["REVIEWER_ID"] == "demo-dispatcher"
    assert values["llm_provider"] == "deepseek"
    assert "LLM_PROVIDER" not in values
    cli.init_demo_settings()
    assert settings.read_bytes() == first
