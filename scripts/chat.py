"""Conversa com o grafo pelo terminal, como um usuário de um dos clientes do seed.

Uso: `make chat` (ou `uv run python scripts/chat.py --user bruno.lima`). Para retomar uma
conversa, passe o ID mostrado na abertura: `--conversation ID`. O comando /historico lista
os checkpoints.
Exige o Postgres com o seed e a base (`make db-up migrate seed kb-ingest`), o Ollama
com o bge-m3 e uma chave de modelo no .env.
"""

import os

os.environ.setdefault("LANGGRAPH_STRICT_MSGPACK", "true")  # antes de importar o LangGraph

import argparse
import asyncio
import logging
from uuid import UUID

from sqlalchemy import select

from self_service_agent.domain.models import UserRole
from self_service_agent.graph.builder import build_graph
from self_service_agent.graph.conversation import Conversation, TurnResult
from self_service_agent.graph.state import SupportContext
from self_service_agent.infra.db import create_engine, create_sessions
from self_service_agent.infra.persistence import open_persistence
from self_service_agent.infra.repositories import ConversationRepository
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
    if (changed := state.get("memory_update")) is not None:
        details.append(f"memória: gravou {changed['saved']}, apagou {changed['forgotten']}")
    if summarized := state.get("summarized_messages", 0):
        details.append(f"resumo: cobre {summarized} mensagens")
    for usage in state.get("llm_usage", []):
        cost = "?" if usage["cost_usd"] is None else f"US$ {usage['cost_usd']:.5f}"
        fallback = ", fallback" if usage["fallback_used"] else ""
        details.append(
            f"modelo: {usage['served_model']} ({cost}, {usage['latency_ms']} ms{fallback})"
        )
    lines.append("  " + "\n  ".join(details))
    return "\n".join(lines)


async def talk(conversation: Conversation) -> None:
    while True:
        try:
            text = await asyncio.to_thread(input, "\nVocê: ")
        except (EOFError, KeyboardInterrupt):
            return
        command = text.strip().lower()
        if command in EXIT_COMMANDS:
            return
        if command == "/historico":
            for point in await conversation.checkpoints(limit=20):
                following = ", ".join(point.next_nodes) or "(fim)"
                print(f"  passo {point.step:>3}  {point.checkpoint_id}  próximo: {following}")
            continue
        print(describe(await conversation.send(text)))


async def main(user_handle: str, conversation_id: UUID | None) -> None:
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
        async with sessions.begin() as session:
            conversations = ConversationRepository(session)
            if conversation_id is None:
                conversation_id = await conversations.create(
                    tenant_id=user.tenant_id, user_id=user.id
                )
            elif not await conversations.belongs_to(
                tenant_id=user.tenant_id, user_id=user.id, conversation_id=conversation_id
            ):
                raise SystemExit(f"Conversa {conversation_id} não encontrada para {user_handle}.")

        async with open_persistence(
            settings.database_url.get_secret_value(), memory_ttl_days=settings.memory_ttl_days
        ) as persistence:
            graph = build_graph(persistence.checkpointer, persistence.store)
            print(f"Conversando como {user.name} ({user.email}). Digite /sair para encerrar.")
            print(f"Conversa {conversation_id}")
            await talk(Conversation(graph, context, str(conversation_id)))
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
    parser.add_argument("--conversation", type=UUID, help="ID de uma conversa a retomar")
    arguments = parser.parse_args()
    asyncio.run(main(arguments.user, arguments.conversation))
