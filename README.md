# Motor de atendimento e autosserviço multiagente

Projeto de estudo que simula o autosserviço B2B de um fornecedor fictício de ERP com LangGraph, LiteLLM, FastAPI e Langfuse. Todos os dados são sintéticos.

**Estado:** política de risco e aprovação humana (Fase 6). Ações passam por regras em código: algumas pedem a confirmação do cliente, outras esperam um operador, e as de risco alto vão para uma pessoa. A pausa sobrevive a um reinício, e cada ação é executada no máximo uma vez. Antes disso:

- persistência e memória (Fase 5). As conversas ficam no Postgres e sobrevivem a um reinício, conversas longas são resumidas, e as preferências do cliente valem em outras conversas até ele pedir para apagar;
- especialistas reais (Fase 4). O de conhecimento responde com citações de uma base de 27 artigos, usando busca híbrida (texto e vetores) no Postgres. Os de faturas e acessos consultam o banco por ferramentas e propõem ações;
- o grafo com triagem, esclarecimento e transferência para humano (Fase 3);
- execução idempotente de ações e isolamento por cliente no Postgres (Fase 2);
- o gateway de modelos com fallback (Fase 1), validado com o Gemini. Falta validar com a Anthropic.

O desenho completo e as próximas fases estão em [PLANEJAMENTO.md](PLANEJAMENTO.md).

## Como rodar

Requer [uv](https://docs.astral.sh/uv/) 0.13 ou superior e Docker com Compose. O `uv` baixa o Python 3.13 se necessário. A base de conhecimento usa embeddings locais do [Ollama](https://ollama.com): `ollama pull bge-m3`.

```bash
make install            # instala as dependências
make check              # lint, tipos e testes rápidos, sem banco
make db-up              # sobe o Postgres 17 com pgvector
make migrate seed       # cria as tabelas, inclusive as do LangGraph, e os dados sintéticos
make kb-ingest          # carrega data/kb/ na base de conhecimento (exige o Ollama)
make test-integration   # testes contra o Postgres, em um banco separado
make chat               # conversa com o grafo pelo terminal (exige uma chave no .env)
make run                # API em http://127.0.0.1:8000, documentação em /docs
```

Para retomar uma conversa do chat: `uv run python scripts/chat.py --conversation ID`, com o ID mostrado na abertura.

Pedidos que exigem operador, como "Aumente nossas licenças de 50 para 80", ficam em uma fila:

```bash
uv run python scripts/approvals.py list        # o que espera decisão
uv run python scripts/approvals.py approve ID  # ou: reject ID --reason "..."
uv run python scripts/approvals.py reconcile   # expira e retoma o que ficou para trás
```

`make help` lista todos os comandos. O diagrama do grafo, gerado do código, está em [docs/graph.mmd](docs/graph.mmd).

A API ainda não usa o grafo. Para testar com modelos reais:

```bash
cp .env.example .env   # preencha ao menos uma das chaves
make test-llm          # pode gerar custo na conta dos provedores
```

Opcionalmente, a triagem pode rodar em um modelo local, testado em uma placa de 4 GB. Baixe com `ollama pull qwen3:4b` e defina `APP_LOCAL_TRIAGE_MODEL=qwen3:4b` no `.env`. Os especialistas continuam na nuvem, que também serve de reserva para a triagem. Detalhes no [ADR 0006](docs/adr/0006-triagem-local-opcional.md).
