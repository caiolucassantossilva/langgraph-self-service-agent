# Motor de atendimento e autosserviço multiagente

Projeto de estudo que simula o autosserviço B2B de um fornecedor fictício de ERP com LangGraph, LiteLLM, FastAPI e Langfuse. Todos os dados são sintéticos.

**Estado:** contratos e gateway de modelos implementados (Fase 1), validados com o Gemini. Falta validar com a Anthropic. O desenho completo e as próximas fases estão em [PLANEJAMENTO.md](PLANEJAMENTO.md).

## Como rodar

Requer [uv](https://docs.astral.sh/uv/) 0.13 ou superior. O `uv` baixa o Python 3.13 se necessário.

```bash
make install   # instala as dependências
make check     # lint, tipos e testes
make run       # API em http://127.0.0.1:8000, documentação em /docs
```

A API ainda não usa modelos. Para testar o gateway com modelos reais:

```bash
cp .env.example .env   # preencha ao menos uma das chaves
make test-llm          # pode gerar custo na conta dos provedores
```
