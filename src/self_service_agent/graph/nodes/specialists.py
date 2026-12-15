"""Especialistas provisórios. Na Fase 4 viram subgrafos com modelo e ferramentas.

Por ora respondem um texto fixo, o que basta para testar as rotas de ponta a ponta.
"""

from collections.abc import Awaitable
from typing import Protocol

from self_service_agent.contracts.specialist import Answer
from self_service_agent.graph.routing import decide_after_specialist
from self_service_agent.graph.state import SupportState


class SpecialistNode(Protocol):
    # O LangGraph identifica o tipo do nó pelo nome do parâmetro, `state`.
    def __call__(self, state: SupportState) -> Awaitable[SupportState]: ...


_AREAS = {
    "knowledge_agent": "dúvidas de uso",
    "billing_agent": "financeiro",
    "access_agent": "acessos e licenças",
}


def placeholder_specialist(name: str) -> SpecialistNode:
    area = _AREAS[name]

    async def node(state: SupportState) -> SupportState:
        result = Answer(
            kind="answer",
            text=f"Seu pedido foi encaminhado para a área de {area}, que entra em operação "
            "em breve.",
            citations=[],
        )
        decision = decide_after_specialist(result)
        return {"specialist_result": result.model_dump(mode="json"), "route": decision.route}

    node.__name__ = name
    return node
