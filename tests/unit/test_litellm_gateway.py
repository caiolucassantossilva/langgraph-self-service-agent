"""Testa o gateway com o Router real e respostas simuladas, sem rede."""

from collections.abc import Callable
from typing import Any

import litellm
import pytest
from litellm.exceptions import (
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    RateLimitError,
    Timeout,
)
from pydantic import SecretStr

from self_service_agent.contracts.triage import Intent, TriageResult
from self_service_agent.llm.gateway import LLMOutputInvalid, LLMUnavailable
from self_service_agent.llm.litellm_gateway import LiteLLMGateway, build_router
from self_service_agent.settings import Settings

KEY = SecretStr("chave-ficticia")
MESSAGES = [{"role": "user", "content": "Quero a fatura 1042"}]
VALID = TriageResult(
    intent=Intent.BILLING,
    secondary_intents=[],
    confidence=0.9,
    summary="Fatura 1042",
    clarifying_question=None,
).model_dump_json()


HAIKU = "anthropic/claude-haiku-5-5"
FLASH_LITE = "gemini/gemini-3.5-flash-lite"
OPUS = "anthropic/claude-opus-5-5"
SONNET = "anthropic/claude-sonnet-5-5"
FLASH = "gemini/gemini-3.8-flash"
QWEN = "ollama_chat/qwen3:4b"


def failure(status: int) -> Exception:
    errors: dict[int, Callable[..., Exception]] = {
        400: BadRequestError,
        401: AuthenticationError,
        408: Timeout,
        429: RateLimitError,
        500: InternalServerError,
    }
    return errors[status](message="falha simulada", llm_provider="teste", model="teste")


class Provider:
    """Responde no lugar da rede. O Router, as retentativas e o fallback são os reais."""

    def __init__(self, replies: dict[str, str | Exception]) -> None:
        self.replies = replies
        self.attempts: list[str] = []
        self.calls: list[dict[str, Any]] = []
        self._original = litellm.acompletion

    async def acompletion(self, *args: Any, **kwargs: Any) -> Any:
        model = kwargs["model"]
        self.attempts.append(model)
        self.calls.append(kwargs)
        return await self._original(*args, **kwargs, mock_response=self.replies[model])


Install = Callable[[dict[str, str | Exception]], tuple[LiteLLMGateway, Provider]]


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> Install:
    def install(
        replies: dict[str, str | Exception],
    ) -> tuple[LiteLLMGateway, Provider]:
        fake = Provider(replies)
        monkeypatch.setattr(litellm, "acompletion", fake.acompletion)
        return LiteLLMGateway(build_router({"anthropic": KEY, "gemini": KEY})), fake

    return install


def response(
    content: str | None, finish_reason: str = "stop", cost: float | None = 0.01
) -> litellm.ModelResponse:
    result = litellm.ModelResponse(
        model="claude-haiku-5-5",
        choices=[
            {
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish_reason,
                "index": 0,
            }
        ],
        usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    )
    result._hidden_params = {"response_cost": cost, "additional_headers": {}}
    return result


class ScriptedRouter:
    """Devolve respostas em sequência e guarda as mensagens enviadas."""

    def __init__(self, *responses: litellm.ModelResponse) -> None:
        self.responses = list(responses)
        self.sent: list[list[dict[str, Any]]] = []

    async def acompletion(self, **kwargs: Any) -> litellm.ModelResponse:
        self.sent.append(kwargs["messages"])
        return self.responses.pop(0)


def scripted(*responses: litellm.ModelResponse) -> tuple[LiteLLMGateway, ScriptedRouter]:
    router: Any = ScriptedRouter(*responses)
    return LiteLLMGateway(router), router


async def test_primary_answers_with_cost_and_tokens(provider: Install) -> None:
    gateway, fake = provider({HAIKU: VALID})

    result, usage = await gateway.parse(alias="triage", messages=MESSAGES, schema=TriageResult)

    assert result.intent is Intent.BILLING
    assert fake.attempts == [HAIKU]
    assert usage.served_model == "claude-haiku-5-5"
    assert usage.fallback_used is False
    assert usage.calls == 1
    assert usage.input_tokens > 0
    assert usage.cost_usd is not None
    assert usage.cost_usd > 0


@pytest.mark.parametrize(
    ("status", "primary_attempts"),
    [
        pytest.param(429, 2, id="limite-tenta-de-novo"),
        pytest.param(500, 2, id="erro-do-servidor-tenta-de-novo"),
        pytest.param(408, 1, id="timeout-nao-insiste"),
        pytest.param(401, 1, id="chave-invalida-nao-insiste"),
        pytest.param(400, 1, id="pedido-invalido-nao-insiste"),
    ],
)
async def test_gemini_answers_when_the_primary_fails(
    provider: Install, status: int, primary_attempts: int
) -> None:
    gateway, fake = provider({HAIKU: failure(status), FLASH_LITE: VALID})

    _, usage = await gateway.parse(alias="triage", messages=MESSAGES, schema=TriageResult)

    assert fake.attempts == [HAIKU] * primary_attempts + [FLASH_LITE]
    assert usage.fallback_used is True
    assert "gemini" in usage.served_model


@pytest.mark.parametrize(
    "status",
    [
        pytest.param(408, id="timeout"),
        pytest.param(401, id="chave-invalida"),
        pytest.param(429, id="limite-depois-da-retentativa"),
    ],
)
async def test_failed_primary_is_skipped_by_the_next_calls(provider: Install, status: int) -> None:
    """Cooldown: só a primeira chamada paga a espera pelo primário que falhou."""
    gateway, fake = provider({HAIKU: failure(status), FLASH_LITE: VALID})

    await gateway.parse(alias="triage", messages=MESSAGES, schema=TriageResult)
    fake.attempts.clear()
    _, usage = await gateway.parse(alias="triage", messages=MESSAGES, schema=TriageResult)

    assert fake.attempts == [FLASH_LITE]
    assert usage.fallback_used is True


async def test_last_model_of_the_chain_is_always_tried(provider: Install) -> None:
    """Sem isso, uma falha do último modelo deixaria o alias inteiro fora do ar no cooldown."""
    gateway, fake = provider({HAIKU: failure(408), FLASH_LITE: failure(408)})

    with pytest.raises(LLMUnavailable):
        await gateway.parse(alias="triage", messages=MESSAGES, schema=TriageResult)
    fake.attempts.clear()
    with pytest.raises(LLMUnavailable):
        await gateway.parse(alias="triage", messages=MESSAGES, schema=TriageResult)

    assert fake.attempts == [FLASH_LITE]


async def test_bad_request_does_not_take_the_model_out_of_the_route(provider: Install) -> None:
    """Um pedido inválido é culpa do pedido, não do modelo: o próximo tenta o primário."""
    gateway, fake = provider({HAIKU: failure(400), FLASH_LITE: VALID})

    await gateway.parse(alias="triage", messages=MESSAGES, schema=TriageResult)
    fake.attempts.clear()
    await gateway.parse(alias="triage", messages=MESSAGES, schema=TriageResult)

    assert fake.attempts == [HAIKU, FLASH_LITE]


async def test_specialist_goes_through_the_whole_chain(provider: Install) -> None:
    gateway, fake = provider({SONNET: failure(401), FLASH: failure(408), FLASH_LITE: "ok"})

    _, usage = await gateway.chat(alias="specialist", messages=MESSAGES)

    assert fake.attempts == [SONNET, FLASH, FLASH_LITE]
    assert "flash-lite" in usage.served_model


async def test_unavailable_when_every_model_fails(provider: Install) -> None:
    gateway, _ = provider({HAIKU: failure(500), FLASH_LITE: failure(500)})

    with pytest.raises(LLMUnavailable):
        await gateway.parse(alias="triage", messages=MESSAGES, schema=TriageResult)


async def test_strong_never_falls_back(provider: Install) -> None:
    gateway, fake = provider({OPUS: failure(401)})

    with pytest.raises(LLMUnavailable):
        await gateway.chat(alias="strong", messages=MESSAGES)

    assert fake.attempts == [OPUS]


async def test_gemini_becomes_primary_when_it_is_the_only_provider(provider: Install) -> None:
    _, fake = provider({FLASH_LITE: VALID})
    gateway = LiteLLMGateway(build_router({"anthropic": None, "gemini": KEY}))

    _, usage = await gateway.parse(alias="triage", messages=MESSAGES, schema=TriageResult)

    assert fake.attempts == [FLASH_LITE]
    assert usage.fallback_used is False


def local_gateway() -> LiteLLMGateway:
    settings = Settings(
        _env_file=None,
        local_triage_model="qwen3:4b",
        ollama_base_url="http://ollama.teste",
        anthropic_api_key=None,
        gemini_api_key=KEY,
    )
    return LiteLLMGateway.from_settings(settings)


async def test_local_model_answers_the_triage_for_free(provider: Install) -> None:
    _, fake = provider({QWEN: VALID})

    _, usage = await local_gateway().parse(alias="triage", messages=MESSAGES, schema=TriageResult)

    assert fake.attempts == [QWEN]
    assert usage.fallback_used is False
    assert usage.cost_usd == 0
    sent = fake.calls[0]
    assert sent["api_base"] == "http://ollama.teste"
    assert sent["think"] is False
    assert "reasoning_effort" not in sent
    assert sent.get("api_key") is None  # a chave da nuvem não vai para o Ollama


@pytest.mark.parametrize("status", [408, 500], ids=["timeout", "erro"])
async def test_cloud_takes_over_when_the_local_model_fails(provider: Install, status: int) -> None:
    _, fake = provider({QWEN: failure(status), FLASH_LITE: VALID})

    _, usage = await local_gateway().parse(alias="triage", messages=MESSAGES, schema=TriageResult)

    assert fake.attempts[0] == QWEN
    assert fake.attempts[-1] == FLASH_LITE
    assert usage.fallback_used is True


async def test_local_model_never_serves_the_specialists(provider: Install) -> None:
    _, fake = provider({FLASH: "ok"})

    await local_gateway().chat(alias="specialist", messages=MESSAGES)

    assert fake.attempts == [FLASH]


async def test_alias_without_provider_is_unavailable() -> None:
    gateway = LiteLLMGateway(build_router({"anthropic": None, "gemini": KEY}))

    with pytest.raises(LLMUnavailable):
        await gateway.chat(alias="strong", messages=MESSAGES)


async def test_asks_for_one_correction_and_adds_up_the_usage() -> None:
    gateway, router = scripted(response('{"intent": "vendas"}'), response(VALID))

    result, usage = await gateway.parse(alias="triage", messages=MESSAGES, schema=TriageResult)

    assert result.intent is Intent.BILLING
    assert usage.calls == 2
    assert usage.input_tokens == 20
    assert usage.cost_usd == pytest.approx(0.02)
    assert [m["role"] for m in router.sent[1]] == ["user", "assistant", "user"]
    assert len(MESSAGES) == 1  # o histórico de quem chamou não muda


async def test_gives_up_after_the_correction_and_reports_the_usage() -> None:
    gateway, _ = scripted(response("{}"), response("{}"))

    with pytest.raises(LLMOutputInvalid) as error:
        await gateway.parse(alias="triage", messages=MESSAGES, schema=TriageResult)

    assert error.value.usage.calls == 2


@pytest.mark.parametrize(
    ("content", "finish_reason"),
    [("{", "length"), ("", "content_filter"), (None, "stop")],
)
async def test_rejects_interrupted_or_empty_answers(
    content: str | None, finish_reason: str
) -> None:
    gateway, router = scripted(response(content, finish_reason))

    with pytest.raises(LLMOutputInvalid):
        await gateway.parse(alias="triage", messages=MESSAGES, schema=TriageResult)

    assert len(router.sent) == 1


async def test_unknown_cost_is_not_reported_as_zero() -> None:
    gateway, _ = scripted(response("{}"), response(VALID, cost=None))

    _, usage = await gateway.parse(alias="triage", messages=MESSAGES, schema=TriageResult)

    assert usage.cost_usd is None
