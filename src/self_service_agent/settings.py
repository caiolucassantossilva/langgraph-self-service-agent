"""Configuração da aplicação, lida do ambiente e do arquivo .env."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="APP_",
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,  # "CHAVE=" no .env equivale a não definir a chave
        extra="ignore",
        frozen=True,
        validate_by_name=True,
    )

    environment: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Driver psycopg 3, que atende tanto o SQLAlchemy assíncrono quanto o Alembic.
    database_url: SecretStr = SecretStr("postgresql+psycopg://nexo:nexo@localhost:5432/nexo")

    # Embeddings locais da base de conhecimento (Fase 4), sem custo por chamada.
    ollama_base_url: str = "http://localhost:11434"
    embedding_model: str = "ollama/bge-m3"

    # Sem uso por este prazo, uma memória do cliente expira (§8).
    memory_ttl_days: int = Field(default=180, gt=0)

    # Modelo do Ollama para a triagem, ex.: qwen3:4b. Sem ele, a triagem usa a nuvem (ADR 0006).
    local_triage_model: str | None = None

    # Assina os tokens de desenvolvimento da API. Sem valor padrão: com um segredo público,
    # qualquer pessoa emitiria um token válido. Gere com `openssl rand -hex 32`.
    jwt_secret: SecretStr | None = Field(default=None, min_length=32)

    # De quanto em quanto tempo a API expira aprovações e retoma decisões pendentes.
    reconcile_interval_seconds: float = Field(default=30, gt=0)

    # Nomes convencionais dos provedores, sem o prefixo APP_.
    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    gemini_api_key: SecretStr | None = Field(default=None, validation_alias="GEMINI_API_KEY")


@lru_cache
def get_settings() -> Settings:
    return Settings()
