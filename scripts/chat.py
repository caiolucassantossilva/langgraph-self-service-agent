"""Conversa com o grafo pelo terminal, como um usuário de um dos clientes do seed.

Uso: `make chat` (ou `uv run python scripts/chat.py --user bruno.lima`). Para retomar uma
conversa, passe o ID mostrado na abertura: `--conversation ID`. O comando /historico lista
os checkpoints e /status mostra se há uma aprovação pendente.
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

from self_service_agent.application.approval_flow import ApprovalFlow
from self_service_agent.application.bootstrap import open_app
from self_service_agent.contracts.approval import ApprovalRequest
from self_service_agent.domain.errors import ApprovalError
from self_service_agent.graph.conversation import Conversation, TurnResult
from self_service_agent.infra.repositories import ConversationRepository
from self_service_agent.infra.seed import seed_id
from self_service_agent.infra.tables import UserRow
from self_service_agent.settings import get_settings

EXIT_COMMANDS = {"/sair", "/exit", "/quit"}
YES, NO = {"sim", "s"}, {"não", "nao", "n"}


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
    if (policy := state.get("policy")) is not None:
        details.append(f"risco: {policy['risk']} ({policy['rule_id']})")
    if (execution := state.get("execution")) is not None:
        details.append(f"execução: {execution['status']}")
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


async def talk(conversation: Conversation, flow: ApprovalFlow) -> None:
    shown = await last_reply(conversation)  # o que já estava na conversa retomada
    if shown:
        print(f"\nÚltima resposta: {shown}")
    while True:
        try:
            text = (await asyncio.to_thread(input, "\nVocê: ")).strip()
        except (EOFError, KeyboardInterrupt):
            return
        command = text.lower()
        if command in EXIT_COMMANDS:
            return
        if command == "/historico":
            for point in await conversation.checkpoints(limit=20):
                following = ", ".join(point.next_nodes) or "(fim)"
                print(f"  passo {point.step:>3}  {point.checkpoint_id}  próximo: {following}")
            continue

        pending = await conversation.pending_approval()
        current = await last_reply(conversation)
        if pending is None and current != shown:
            # Um operador decidiu em outro processo enquanto esperávamos a digitação.
            print(f"\nNexo: {current}")
        if command == "/status":
            print("Aguardando decisão." if pending else "Nenhuma pendência.")
        elif pending is not None:
            await answer_pending(pending, command, conversation, flow)
        elif text:
            print(describe(await conversation.send(text)))
        shown = await last_reply(conversation)


async def last_reply(conversation: Conversation) -> str:
    snapshot = await conversation.graph.aget_state(conversation.config)
    return str((snapshot.values.get("reply") or {}).get("message", ""))


async def answer_pending(
    pending: ApprovalRequest, command: str, conversation: Conversation, flow: ApprovalFlow
) -> None:
    """A confirmação é lida pelo código, nunca interpretada por um modelo."""
    if pending.policy.approver == "operator":
        print("Seu pedido ainda espera a decisão da nossa equipe. Use /status para conferir.")
        return
    if command not in YES | NO:
        print("Responda sim ou não. Nada muda sem a sua confirmação.")
        return
    try:
        result = await flow.decide(
            pending.approval_id,
            actor_id=conversation.context.user_id,
            decision="approved" if command in YES else "rejected",
            payload_hash=pending.proposal.payload_hash,
        )
    except ApprovalError as error:
        print(f"Não foi possível registrar a resposta: {error}.")
        print(f"\nNexo: {await last_reply(conversation)}")
        return
    print(describe(result) if result else "Outra sessão já está concluindo este pedido.")


async def main(user_handle: str, conversation_id: UUID | None) -> None:
    async with open_app(get_settings()) as app:
        async with app.sessions() as session:
            user = await session.scalar(
                select(UserRow).where(UserRow.id == seed_id("user", user_handle))
            )
        if user is None or user.tenant_id is None:
            raise SystemExit(
                f"Usuário de cliente {user_handle!r} não encontrado. Rodou `make seed`?"
            )
        async with app.sessions.begin() as session:
            conversations = ConversationRepository(session)
            if conversation_id is None:
                conversation_id = await conversations.create(
                    tenant_id=user.tenant_id, user_id=user.id
                )
            elif not await conversations.belongs_to(
                tenant_id=user.tenant_id, user_id=user.id, conversation_id=conversation_id
            ):
                raise SystemExit(f"Conversa {conversation_id} não encontrada para {user_handle}.")

        context = await app.make_context(user.tenant_id, user.id)
        print(f"Conversando como {user.name} ({user.email}). Digite /sair para encerrar.")
        print(f"Conversa {conversation_id}")
        await talk(Conversation(app.graph, context, str(conversation_id)), app.flow)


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
