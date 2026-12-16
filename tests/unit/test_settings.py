from pathlib import Path

import pytest
from pydantic import ValidationError

from self_service_agent.settings import Settings


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Impede que o .env e as variáveis do desenvolvedor afetem os testes."""
    monkeypatch.chdir(tmp_path)
    for name in (
        "APP_ENVIRONMENT",
        "APP_LOG_LEVEL",
        "APP_LOCAL_TRIAGE_MODEL",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)


def test_uses_defaults_without_environment() -> None:
    settings = Settings()

    assert settings.environment == "development"
    assert settings.log_level == "INFO"


def test_environment_variable_overrides_env_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / ".env").write_text("APP_LOG_LEVEL=DEBUG\nAPP_ENVIRONMENT=test\n")
    monkeypatch.setenv("APP_LOG_LEVEL", "ERROR")

    settings = Settings()

    assert settings.log_level == "ERROR"
    assert settings.environment == "test"


def test_reads_provider_keys_without_exposing_them(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("GEMINI_API_KEY=valor-ficticio\nANTHROPIC_API_KEY=\n")

    settings = Settings()

    assert settings.gemini_api_key is not None
    assert settings.gemini_api_key.get_secret_value() == "valor-ficticio"
    assert "valor-ficticio" not in repr(settings)
    assert settings.anthropic_api_key is None


def test_local_triage_is_off_unless_a_model_is_named(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("APP_LOCAL_TRIAGE_MODEL=\n")
    assert Settings().local_triage_model is None

    (tmp_path / ".env").write_text("APP_LOCAL_TRIAGE_MODEL=qwen3:4b\n")
    assert Settings().local_triage_model == "qwen3:4b"


def test_ignores_unknown_variables(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("OUTRA_VARIAVEL=1\n")

    assert Settings().environment == "development"


def test_rejects_invalid_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_LOG_LEVEL", "BARULHENTO")

    with pytest.raises(ValidationError):
        Settings()
