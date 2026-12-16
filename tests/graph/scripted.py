"""Respostas roteirizadas do modelo para o FakeLLMGateway, no formato da OpenAI."""

import json
from typing import Any

from self_service_agent.llm.gateway import Message


def tool_call(name: str, /, call_id: str = "call-1", **arguments: Any) -> Message:
    """O modelo pede uma ferramenta."""
    return tool_calls((name, call_id, arguments))


def tool_calls(*calls: tuple[str, str, dict[str, Any]]) -> Message:
    """O modelo pede várias ferramentas na mesma resposta."""
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
            for name, call_id, arguments in calls
        ],
    }


def text(content: str) -> Message:
    """O modelo responde em texto, encerrando o laço."""
    return {"role": "assistant", "content": content}
