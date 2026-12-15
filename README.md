# Motor de atendimento e autosserviço multiagente

Projeto de estudo que simula o autosserviço B2B de um fornecedor fictício de ERP com LangGraph, LiteLLM, FastAPI e Langfuse. Todos os dados são sintéticos.

**Estado:** domínio e banco implementados (Fase 2): execução idempotente de ações, isolamento por cliente e dados sintéticos. O gateway de modelos (Fase 1) foi validado com o Gemini; falta validar com a Anthropic. O desenho completo e as próximas fases estão em [PLANEJAMENTO.md](PLANEJAMENTO.md).

## Como rodar

Requer [uv](https://docs.astral.sh/uv/) 0.13 ou superior e Docker com Compose. O `uv` baixa o Python 3.13 se necessário.

```bash
make install            # instala as dependências
make check              # lint, tipos e testes rápidos, sem banco
make db-up              # sobe o Postgres 17 com pgvector
make migrate seed       # cria as tabelas e carrega os dados sintéticos
make test-integration   # testes contra o Postgres, em um banco separado
make run                # API em http://127.0.0.1:8000, documentação em /docs
```

`make help` lista todos os comandos.

A API ainda não usa modelos. Para testar o gateway com modelos reais:

```bash
cp .env.example .env   # preencha ao menos uma das chaves
make test-llm          # pode gerar custo na conta dos provedores
```
