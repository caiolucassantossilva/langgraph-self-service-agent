"""Acesso ao que o LangGraph injeta em cada execução: a thread e o Store."""

from langgraph.config import get_config
from langgraph.runtime import Runtime

from self_service_agent.graph.state import SupportContext
from self_service_agent.memory.store import CustomerMemory


def current_thread_id() -> str:
    thread_id = get_config().get("configurable", {}).get("thread_id")
    if not isinstance(thread_id, str):
        raise RuntimeError("o grafo precisa rodar com thread_id")
    return thread_id


def customer_memory(runtime: Runtime[SupportContext]) -> CustomerMemory:
    """A memória de quem está falando, e de mais ninguém."""
    if runtime.store is None:
        raise RuntimeError("o grafo foi compilado sem Store")
    context = runtime.context
    return CustomerMemory(runtime.store, tenant_id=context.tenant_id, user_id=context.user_id)
