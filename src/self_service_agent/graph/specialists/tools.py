"""Ferramentas dos especialistas, no formato de function calling da OpenAI.

Dois tipos:
- **Leitura:** consultam o domínio e devolvem JSON ao modelo. Nenhuma recebe o cliente
  como argumento: ele vem do contexto do grafo (J7).
- **Terminais:** `ask_customer` e `propose_<ação>`. Encerram o laço com um resultado.
  Propor não executa nada (D1): o código decide depois o que fazer com a proposta.

Os esquemas usam só o subconjunto de JSON Schema aceito pelos dois provedores.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from typing import Any, get_args
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from self_service_agent.contracts.actions import (
    ActionDraft,
    CancelContract,
    ChangeLicenseSeats,
    GrantCredit,
    ReissueInvoice,
    ResetUserAccess,
)
from self_service_agent.contracts.base import Contract
from self_service_agent.domain.services import DomainServices

Json = dict[str, Any]

# Chaves de JSON Schema que Anthropic e Gemini aceitam em parâmetros de ferramentas.
_PORTABLE_KEYS = {"type", "description", "enum", "format", "items", "properties", "required"}


@dataclass(frozen=True)
class ToolContext:
    tenant_id: UUID
    services: DomainServices
    today: date


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class ReadTool[A: ToolArgs]:
    name: str
    description: str
    args: type[A]
    run: Callable[[A, ToolContext], Awaitable[Json]]

    def definition(self) -> Json:
        return function_definition(self.name, self.description, self.args.model_json_schema())

    async def call(self, raw_arguments: str, context: ToolContext) -> Json:
        """Valida os argumentos e executa. Argumento inválido volta ao modelo como erro."""
        try:
            args = self.args.model_validate_json(raw_arguments or "{}")
        except ValidationError as error:
            return {"error": "invalid_arguments", "details": describe_errors(error)}
        return await self.run(args, context)


class AskCustomer(Contract):
    question: str = Field(max_length=300, description="Pergunta curta, em português.")


ASK_CUSTOMER = "ask_customer"

ActionModel = (
    type[ReissueInvoice]
    | type[GrantCredit]
    | type[ResetUserAccess]
    | type[ChangeLicenseSeats]
    | type[CancelContract]
)


@dataclass(frozen=True)
class ProposalTool:
    """Gera `propose_<ação>` a partir do contrato da ação: um esquema só, sem cópia."""

    action: ActionModel
    description: str

    @property
    def action_type(self) -> str:
        [value] = get_args(self.action.model_fields["type"].annotation)
        return str(value)

    @property
    def name(self) -> str:
        return f"propose_{self.action_type}"

    def definition(self) -> Json:
        schema = self.action.model_json_schema()
        schema["properties"].pop("type")
        schema["required"].remove("type")
        schema["properties"]["justification"] = {
            "type": "string",
            "description": "Por que a ação atende ao pedido do cliente, em uma frase.",
        }
        schema["required"].append("justification")
        return function_definition(self.name, self.description, schema)

    def parse(self, raw_arguments: str) -> ActionDraft:
        """Monta o rascunho. Levanta ValidationError ou ValueError se os argumentos forem ruins."""
        data = json.loads(raw_arguments or "{}")
        if not isinstance(data, dict):
            raise ValueError("os argumentos devem ser um objeto")
        justification = data.pop("justification", None)
        return ActionDraft.model_validate(
            {"action": {**data, "type": self.action_type}, "justification": justification}
        )


def function_definition(name: str, description: str, schema: Json) -> Json:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": portable_schema(schema),
        },
    }


def portable_schema(schema: Json) -> Json:
    """Reduz um JSON Schema do Pydantic ao que os dois provedores aceitam.

    - `anyOf` (ex.: Decimal aceita número ou texto) vira a primeira opção não nula;
    - `const` vira `enum` de um valor;
    - restrições como `maxLength` e `exclusiveMinimum` saem: o Pydantic as confere
      depois, e o erro volta ao modelo.
    """
    if "anyOf" in schema:
        options = [option for option in schema["anyOf"] if option.get("type") != "null"]
        merged = {**options[0], **{k: v for k, v in schema.items() if k != "anyOf"}}
        return portable_schema(merged)
    if "const" in schema:
        schema = {**schema, "enum": [schema["const"]]}
    result: Json = {}
    for key, value in schema.items():
        if key not in _PORTABLE_KEYS:
            continue
        if key == "properties":
            result[key] = {name: portable_schema(prop) for name, prop in value.items()}
        elif key == "items":
            result[key] = portable_schema(value)
        else:
            result[key] = value
    if result.get("type") == "object":
        result.setdefault("properties", {})
        result["additionalProperties"] = False
    return result


def describe_errors(error: ValidationError) -> str:
    """Resume os erros sem repetir os valores recebidos."""
    return "; ".join(
        f"{'.'.join(map(str, item['loc'])) or 'raiz'}: {item['msg']}"
        for item in error.errors(include_input=False, include_url=False)
    )


ASK_CUSTOMER_DEFINITION = function_definition(
    ASK_CUSTOMER,
    "Faz uma pergunta ao cliente quando falta um dado para continuar, como o número da "
    "fatura ou qual usuário. Encerra sua vez: a resposta chega na próxima mensagem.",
    AskCustomer.model_json_schema(),
)
