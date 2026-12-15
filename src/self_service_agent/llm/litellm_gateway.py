"""Implementação do gateway com o Router do LiteLLM."""

import logging
import time
from collections.abc import Mapping
from typing import Any

import litellm
import openai
from litellm.router import Router
from litellm.types.router import RetryPolicy, RouterRateLimitError
from pydantic import BaseModel, SecretStr, ValidationError

from self_service_agent.llm.gateway import (
    Alias,
    LLMOutputInvalid,
    LLMUnavailable,
    LLMUsage,
    Message,
)
from self_service_agent.llm.models import CATALOG, ModelSpec, Provider
from self_service_agent.settings import Settings

logger = logging.getLogger(__name__)

litellm.suppress_debug_info = True

# Só falhas transitórias e rápidas merecem nova tentativa no mesmo modelo. As demais vão
# direto para o fallback, inclusive timeout: insistir dobraria a espera do cliente.
_RETRY_POLICY = RetryPolicy(
    TimeoutErrorRetries=0,
    RateLimitErrorRetries=1,
    InternalServerErrorRetries=1,
    ServiceUnavailableErrorRetries=1,
    BadRequestErrorRetries=0,
    AuthenticationErrorRetries=0,
    ContentPolicyViolationErrorRetries=0,
    NotFoundErrorRetries=0,
    DefaultRetries=0,
)


def build_router(
    keys: Mapping[Provider, SecretStr | None],
    catalog: Mapping[Alias, tuple[ModelSpec, ...]] = CATALOG,
) -> Router:
    """Monta o Router apenas com os provedores que têm chave.

    O primeiro modelo disponível de cada alias é o primário. Assim, o projeto funciona
    com um único provedor, embora sem fallback.
    """
    model_list: list[dict[str, Any]] = []
    fallbacks: list[dict[str, list[str]]] = []

    for alias, specs in catalog.items():
        groups: list[str] = []
        for spec in specs:
            key = keys.get(spec.provider)
            if key is None:
                continue
            group = alias if not groups else f"{alias}-fallback-{len(groups)}"
            groups.append(group)
            model_list.append(
                {
                    "model_name": group,
                    "litellm_params": {
                        "model": spec.model,
                        "api_key": key.get_secret_value(),
                        "max_tokens": spec.max_tokens,
                        "timeout": spec.timeout_s,
                        "reasoning_effort": spec.reasoning_effort,
                    },
                }
            )
        if len(groups) > 1:
            fallbacks.append({alias: groups[1:]})
        elif not groups:
            logger.warning("alias %s sem modelo: falta a chave do provedor", alias)

    return Router(model_list=model_list, fallbacks=fallbacks, retry_policy=_RETRY_POLICY)


class LiteLLMGateway:
    def __init__(self, router: Router) -> None:
        self._router = router

    @classmethod
    def from_settings(cls, settings: Settings) -> "LiteLLMGateway":
        return cls(
            build_router(
                {"anthropic": settings.anthropic_api_key, "gemini": settings.gemini_api_key}
            )
        )

    async def chat(
        self,
        *,
        alias: Alias,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
    ) -> tuple[Message, LLMUsage]:
        message, finish_reason, usage = await self._complete(
            alias, messages, {"tools": tools} if tools else {}
        )
        _ensure_usable(message, finish_reason, usage)
        return message, usage

    async def parse[T: BaseModel](
        self, *, alias: Alias, messages: list[Message], schema: type[T]
    ) -> tuple[T, LLMUsage]:
        options = {"response_format": schema}
        message, finish_reason, usage = await self._complete(alias, messages, options)
        _ensure_usable(message, finish_reason, usage)
        try:
            return schema.model_validate_json(message.get("content") or ""), usage
        except ValidationError as error:
            logger.warning("saída de %s inválida, pedindo correção", alias)
            correction = {
                "role": "user",
                "content": "A resposta não segue o formato exigido. Corrija e responda de novo.\n"
                f"Erros: {_describe(error)}",
            }

        message, finish_reason, retry_usage = await self._complete(
            alias, [*messages, message, correction], options
        )
        usage += retry_usage
        _ensure_usable(message, finish_reason, usage)
        try:
            return schema.model_validate_json(message.get("content") or ""), usage
        except ValidationError as error:
            raise LLMOutputInvalid(_describe(error), usage) from error

    async def _complete(
        self, alias: Alias, messages: list[Any], options: dict[str, Any]
    ) -> tuple[Message, str, LLMUsage]:
        started = time.perf_counter()
        try:
            response: Any = await self._router.acompletion(
                model=alias, messages=messages, **options
            )
        # RouterRateLimitError (todos os modelos em cooldown) não herda de APIError.
        except (openai.APIError, RouterRateLimitError) as error:
            raise LLMUnavailable(f"nenhum modelo de {alias!r} respondeu") from error
        latency_ms = round((time.perf_counter() - started) * 1000)

        choice = response.choices[0]
        usage = _read_usage(alias, response, latency_ms)
        if usage.fallback_used:
            logger.warning("alias %s atendido por fallback: %s", alias, usage.served_model)
        return choice.message.model_dump(exclude_none=True), choice.finish_reason, usage


def _read_usage(alias: Alias, response: Any, latency_ms: int) -> LLMUsage:
    hidden = response._hidden_params
    headers = hidden.get("additional_headers") or {}
    details = getattr(response.usage, "prompt_tokens_details", None)
    return LLMUsage(
        requested_alias=alias,
        served_model=response.model,
        calls=1,
        input_tokens=response.usage.prompt_tokens,
        output_tokens=response.usage.completion_tokens,
        cached_tokens=getattr(details, "cached_tokens", None) or 0,
        cost_usd=hidden.get("response_cost"),
        latency_ms=latency_ms,
        fallback_used=headers.get("x-litellm-attempted-fallbacks", 0) > 0,
    )


def _ensure_usable(message: Message, finish_reason: str, usage: LLMUsage) -> None:
    """Recusa respostas cortadas, bloqueadas ou vazias antes de interpretá-las."""
    if finish_reason in ("length", "content_filter"):
        raise LLMOutputInvalid(f"resposta interrompida: {finish_reason}", usage)
    if not message.get("content") and not message.get("tool_calls"):
        raise LLMOutputInvalid("resposta vazia", usage)


def _describe(error: ValidationError) -> str:
    """Resume os erros sem repetir o valor recebido, que pode conter dados pessoais."""
    return "; ".join(
        f"{'.'.join(map(str, item['loc'])) or 'raiz'}: {item['msg']}"
        for item in error.errors(include_input=False, include_url=False)
    )
