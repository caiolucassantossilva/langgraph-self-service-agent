"""Fila de aprovações do operador, pelo terminal. Na Fase 8, vira uma tela.

Uso:
    uv run python scripts/approvals.py list
    uv run python scripts/approvals.py approve ID [--user paula.viana]
    uv run python scripts/approvals.py reject ID --reason "Fora da política comercial"
    uv run python scripts/approvals.py reconcile

`reconcile` expira o que venceu e retoma conversas cuja decisão foi gravada, mas que não
continuaram, por exemplo porque o processo caiu.
"""

import os

os.environ.setdefault("LANGGRAPH_STRICT_MSGPACK", "true")  # antes de importar o LangGraph

import argparse
import asyncio
import logging

from self_service_agent.application.bootstrap import App, open_app
from self_service_agent.contracts.approval import ApprovalRecord
from self_service_agent.domain.errors import ApprovalError
from self_service_agent.graph.action_text import describe_action
from self_service_agent.infra.seed import seed_id
from self_service_agent.settings import get_settings


def describe(record: ApprovalRecord) -> str:
    request = record.request
    line = describe_action(request.proposal.action, request.before, request.after)
    return (
        f"{request.approval_id}\n  {line}\n"
        f"  risco {request.policy.risk.value}: {request.policy.reason}\n"
        f"  justificativa do agente: {request.proposal.justification}\n"
        f"  expira em {request.expires_at.astimezone():%d/%m/%Y %H:%M}"
    )


async def decide(app: App, arguments: argparse.Namespace) -> None:
    pending = await app.approvals.list_pending_for_operators()
    record = next((r for r in pending if str(r.request.approval_id) == arguments.id), None)
    if record is None:
        raise SystemExit("Solicitação não encontrada, já decidida ou expirada.")
    print(describe(record))
    try:
        result = await app.flow.decide(
            record.request.approval_id,
            actor_id=seed_id("user", arguments.user),
            decision="approved" if arguments.command == "approve" else "rejected",
            payload_hash=record.request.proposal.payload_hash,
            reason=arguments.reason,
        )
    except ApprovalError as error:
        raise SystemExit(f"Decisão recusada: {error}.") from error
    print(f"\nResposta ao cliente: {result.reply.message}" if result else "Já em andamento.")


async def main(arguments: argparse.Namespace) -> None:
    async with open_app(get_settings()) as app:
        if arguments.command == "list":
            pending = await app.approvals.list_pending_for_operators()
            print("\n\n".join(describe(r) for r in pending) or "Nada pendente.")
        elif arguments.command == "reconcile":
            print(f"Conversas retomadas: {await app.flow.reconcile()}")
        else:
            await decide(app, arguments)


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    parser = argparse.ArgumentParser(description="Fila de aprovações da Nexo ERP.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="mostra o que espera um operador")
    commands.add_parser("reconcile", help="expira e retoma o que ficou para trás")
    for name in ("approve", "reject"):
        command = commands.add_parser(name)
        command.add_argument("id")
        command.add_argument("--user", default="paula.viana", help="operador do seed")
        command.add_argument("--reason", help="motivo, mostrado ao cliente se for recusa")
    asyncio.run(main(parser.parse_args()))
