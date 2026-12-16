"""Especialista de acessos e licenças: usuários, módulos contratados e contrato."""

from pydantic import Field

from self_service_agent.contracts.actions import CancelContract, ChangeLicenseSeats, ResetUserAccess
from self_service_agent.graph.specialists.agent import AgentSpec
from self_service_agent.graph.specialists.tools import (
    Json,
    ProposalTool,
    ReadTool,
    ToolArgs,
    ToolContext,
)
from self_service_agent.llm.prompts import access_system
from self_service_agent.rag.embeddings import normalize_words


class FindUsersArgs(ToolArgs):
    name: str = Field(
        default="",
        description="Nome ou parte do nome do usuário. Vazio lista todos os usuários.",
    )


class NoArgs(ToolArgs):
    pass


async def find_users(args: FindUsersArgs, context: ToolContext) -> Json:
    wanted = normalize_words(args.name)
    users = await context.services.list_users(tenant_id=context.tenant_id)
    found = [u for u in users if all(w in normalize_words(u.name) for w in wanted)]
    # Sem e-mail: o modelo não precisa dele para propor o desbloqueio.
    return {
        "users": [
            {"id": str(u.id), "name": u.name, "role": u.role.value, "status": u.status.value}
            for u in found
        ]
    }


async def get_contract(args: NoArgs, context: ToolContext) -> Json:
    contract = await context.services.get_contract(tenant_id=context.tenant_id)
    if contract is None:
        return {"error": "not_found", "message": "O cliente não tem contrato ativo."}
    return {
        "contract": {
            "id": str(contract.id),
            "number": contract.number,
            "status": contract.status.value,
            "starts_on": contract.starts_on.isoformat(),
            "modules": [
                {"code": m.code, "name": m.name, "seats": m.seats} for m in contract.modules
            ],
        }
    }


ACCESS = AgentSpec(
    name="access_agent",
    system_prompt=access_system,
    read_tools=(
        ReadTool(
            "find_users",
            "Procura usuários da empresa do cliente pelo nome e mostra papel e status.",
            FindUsersArgs,
            find_users,
        ),
        ReadTool(
            "get_contract",
            "Mostra o contrato ativo do cliente, com os módulos e as licenças de cada um.",
            NoArgs,
            get_contract,
        ),
    ),
    proposals=(
        ProposalTool(
            ResetUserAccess,
            "Propõe desbloquear um usuário bloqueado. target_user_id é o id de find_users.",
        ),
        ProposalTool(
            ChangeLicenseSeats,
            "Propõe mudar a quantidade de licenças de um módulo. new_quantity é o total "
            "desejado, não a diferença.",
        ),
        ProposalTool(
            CancelContract,
            "Propõe cancelar o contrato do cliente. contract_id é o id de get_contract.",
        ),
    ),
)
