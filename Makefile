.DEFAULT_GOAL := help
.PHONY: help install lint format typecheck test test-integration test-llm check check-all run \
	db-up db-down migrate seed kb-ingest snapshot chat token

help: ## Lista os comandos disponíveis
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "%-18s %s\n", $$1, $$2}'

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

test: ## Executa os testes que não dependem de serviços externos
	uv run pytest

test-integration: ## Testa contra o Postgres (exige make db-up)
	uv run pytest -m integration

test-llm: ## Testa os modelos reais (exige chaves no .env, pode gerar custo)
	@# O LiteLLM não fecha a conexão após um timeout; o aviso não indica falha nossa.
	uv run pytest -m llm -v -rs --log-cli-level=WARNING \
		-W ignore::pytest.PytestUnraisableExceptionWarning

snapshot: ## Regenera docs/graph.mmd depois de mudar o grafo
	UPDATE_SNAPSHOTS=1 uv run pytest tests/graph/test_diagram.py -q

check: lint typecheck test ## Verificações rápidas, sem banco nem LLM

check-all: check test-integration ## Verificações rápidas e testes de integração

db-up: ## Sobe o Postgres local e espera ficar pronto
	docker compose up -d --wait

db-down: ## Para o Postgres local (os dados ficam no volume)
	docker compose down

migrate: ## Aplica as migrações e cria as tabelas do LangGraph no banco de desenvolvimento
	uv run alembic upgrade head
	uv run python -m self_service_agent.infra.persistence

seed: ## Recria os dados sintéticos no banco de desenvolvimento
	uv run python -m self_service_agent.infra.seed

kb-ingest: ## Ingere data/kb/ na base de conhecimento (exige o Ollama com o bge-m3)
	uv run python -m self_service_agent.rag.ingest

chat: ## Conversa com o grafo pelo terminal (exige make db-up seed kb-ingest e uma chave)
	uv run python scripts/chat.py

WHO ?= ana.souza
token: ## Emite um token de desenvolvimento para a API (ex.: make token WHO=paula.viana)
	@uv run python scripts/issue_token.py --user $(WHO)

run: ## Sobe a API em modo de desenvolvimento (exige APP_JWT_SECRET no .env)
	uv run uvicorn self_service_agent.api.app:create_app --factory --reload
