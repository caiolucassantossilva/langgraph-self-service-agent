.DEFAULT_GOAL := help
.PHONY: help install lint format typecheck test test-llm check run

help: ## Lista os comandos disponíveis
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "%-12s %s\n", $$1, $$2}'

install: ## Instala as dependências do lockfile
	uv sync --locked

lint: ## Verifica lint e formatação
	uv run ruff check .
	uv run ruff format --check .

format: ## Corrige lint e formatação
	uv run ruff check --fix .
	uv run ruff format .

typecheck: ## Verifica os tipos
	uv run mypy

test: ## Executa os testes
	uv run pytest

test-llm: ## Testa os modelos reais (exige chaves no .env, pode gerar custo)
	@# O LiteLLM não fecha a conexão após um timeout; o aviso não indica falha nossa.
	uv run pytest -m llm -v -rs --log-cli-level=WARNING \
		-W ignore::pytest.PytestUnraisableExceptionWarning

check: lint typecheck test ## Executa todas as verificações

run: ## Sobe a API em modo de desenvolvimento
	uv run uvicorn self_service_agent.api.app:create_app --factory --reload
