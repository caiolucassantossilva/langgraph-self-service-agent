"""Montagem do grafo (§6 do plano).

Fase 4: os especialistas são reais. O de conhecimento é um nó; o financeiro e o de
acessos são subgrafos com laço de ferramentas. Fase 5: a memória de longo prazo fica no
Store. Política, aprovação e execução entram na fase seguinte. O diagrama gerado é
comparado com docs/graph.mmd em teste.
"""

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore

from self_service_agent.graph.nodes.handoff import handoff
from self_service_agent.graph.nodes.input import guard_input, load_context
from self_service_agent.graph.nodes.memory import manage_memory, persist_memory
from self_service_agent.graph.nodes.response import compose_response
from self_service_agent.graph.nodes.triage import triage
from self_service_agent.graph.routing import follow_route
from self_service_agent.graph.specialists.access import ACCESS
from self_service_agent.graph.specialists.agent import build_tool_agent
from self_service_agent.graph.specialists.billing import BILLING
from self_service_agent.graph.specialists.knowledge import knowledge_agent
from self_service_agent.graph.state import SupportContext, SupportState, TurnInput

SPECIALISTS = ("knowledge_agent", "billing_agent", "access_agent")

SupportGraph = CompiledStateGraph[SupportState, SupportContext, TurnInput, SupportState]


def build_graph(
    checkpointer: BaseCheckpointSaver[str] | None = None, store: BaseStore | None = None
) -> SupportGraph:
    """Sem `store`, a memória de longo prazo dura só enquanto este grafo existir."""
    graph = StateGraph(SupportState, context_schema=SupportContext, input_schema=TurnInput)

    graph.add_node("load_context", load_context)
    graph.add_node("guard_input", guard_input)
    graph.add_node("triage", triage)
    graph.add_node("knowledge_agent", knowledge_agent)
    # Subgrafos como nós: o laço de ferramentas fica no estado deles (§7.5).
    graph.add_node("billing_agent", build_tool_agent(BILLING))
    graph.add_node("access_agent", build_tool_agent(ACCESS))
    graph.add_node("manage_memory", manage_memory)
    graph.add_node("handoff", handoff)
    graph.add_node("compose_response", compose_response)
    graph.add_node("persist_memory", persist_memory)

    graph.add_edge(START, "load_context")
    graph.add_edge("load_context", "guard_input")
    # A lista de destinos de cada aresta condicional também desenha o diagrama.
    graph.add_conditional_edges("guard_input", follow_route, ["triage", "compose_response"])
    graph.add_conditional_edges(
        "triage", follow_route, [*SPECIALISTS, "manage_memory", "handoff", "compose_response"]
    )
    for name in (*SPECIALISTS, "manage_memory"):
        graph.add_conditional_edges(name, follow_route, ["compose_response", "handoff"])
    graph.add_edge("handoff", "compose_response")
    graph.add_edge("compose_response", "persist_memory")
    graph.add_edge("persist_memory", END)

    return graph.compile(
        checkpointer=checkpointer, store=store if store is not None else InMemoryStore()
    )
