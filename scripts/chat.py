"""Conversa com o grafo pelo terminal, como um usuário de um dos clientes do seed.

Uso: `make chat` (ou `uv run python scripts/chat.py --user bruno.lima`).
Exige o Postgres com o seed e a base (`make db-up migrate seed kb-ingest`), o Ollama
com o bge-m3 e uma chave de modelo no .env.
"""

import os

os.environ.setdefault("LANGGRAPH_STRICT_MSGPACK", "true")  # antes de importar o LangGraph

import argparse
import asyncio
import logging

from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select

from self_service_agent.domain.models import UserRole
from self_service_agent.graph.builder import build_graph
from self_service_agent.graph.conversation import Conversation, TurnResult
from self_service_agent.graph.state import SupportContext
from self_service_agent.infra.db import create_engine, create_sessions
from self_service_agent.infra.seed import seed_id
from self_service_agent.infra.services import PostgresDomainServices
from self_service_agent.infra.tables import UserRow
from self_service_agent.llm.litellm_gateway import LiteLLMGateway
from self_service_agent.rag.embeddings import LiteLLMEmbedder
from self_service_agent.rag.search import PostgresKnowledgeBase
from self_service_agent.settings import get_settings

EXIT_COMMANDS = {"/sair", "/exit", "/quit"}


def describe(result: TurnResult) -> str:
    state = result.state
    lines = [f"\nNexo [{result.reply.status}]: {result.reply.message}"]
    for number, citation in enumerate(result.reply.citations, start=1):
        lines.append(f"  [{number}] {citation.title}")
    details = [f"nós: {' > '.join(result.nodes)}"]
    if (triage := state.get("triage")) is not None:
        details.append(f"intenção: {triage['intent']} ({triage['confidence']:.2f})")
    if (handoff := state.get("handoff")) is not None:
        details.append(f"escalonamento: {handoff['code']} / {handoff['priority']}")
        if (proposal := handoff.get("proposal")) is not None:
            details.append(f"proposta: {proposal['action']}")
    for usage in state.get("llm_usage", []):
        cost = "?" if usage["cost_usd"] is None else f"US$ {usage['cost_usd']:.5f}"
        fallback = ", fallback" if usage["fallback_used"] else ""
        details.append(
            f"modelo: {usage['served_model']} ({cost}, {usage['latency_ms']} ms{fallback})"
        )
    lines.append("  " + "\n  ".join(details))
    return "\n".join(lines)


async def main(user_handle: str) -> None:
    settings = get_settings()
    engine = create_engine(settings.database_url.get_secret_value())
    sessions = create_sessions(engine)
    try:
        async with sessions() as session:
            user = await session.scalar(
                select(UserRow).where(UserRow.id == seed_id("user", user_handle))
            )
        if user is None or user.tenant_id is None:
            raise SystemExit(
                f"Usuário de cliente {user_handle!r} não encontrado. Rodou `make seed`?"
            )

        context = SupportContext(
            tenant_id=user.tenant_id,
            user_id=user.id,
            role=UserRole(user.role),
            llm=LiteLLMGateway.from_settings(settings),
            services=PostgresDomainServices(sessions),
            kb=PostgresKnowledgeBase(
                sessions,
                LiteLLMEmbedder(
                    model=settings.embedding_model,
                    api_base=settings.ollama_base_url,
                    on_cpu=settings.local_triage_model is not None,
                ),
            ),
        )
        conversation = Conversation(build_graph(InMemorySaver()), context)
        print(f"Conversando como {user.name} ({user.email}). Digite /sair para encerrar.")

        while True:
            try:
                text = await asyncio.to_thread(input, "\nVocê: ")
            except (EOFError, KeyboardInterrupt):
                break
            if text.strip().lower() in EXIT_COMMANDS:
                break
            print(describe(await conversation.send(text)))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    parser = argparse.ArgumentParser(description="Chat de terminal com o grafo da Nexo ERP.")
    parser.add_argument(
        "--user",
        default="ana.souza",
        help="identificador de um usuário do seed (padrão: ana.souza)",
    )
    asyncio.run(main(parser.parse_args().user))
