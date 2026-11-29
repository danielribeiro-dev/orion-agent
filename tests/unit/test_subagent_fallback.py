"""R-17 (Sprint 4.1A, CA-30): subagent cai para o próximo candidato do mesmo tier.

Nunca rebaixa o tier, nunca troca de provider no meio do histórico e, em modo free, nunca vai para
modelo pago. Cadeia esgotada: erro explícito com a lista do que foi tentado.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from orion.gateway.agent_gateway import AgentGateway
from orion.gateway.errors import ProviderAPIError, RateLimitError
from orion.gateway.ledger import CostLedger
from orion.gateway.model_policy import ChainExhausted, ModelPolicy
from orion.gateway.models import (
    LLMRequest,
    LLMResponse,
    LLMResponseChunk,
    ModelSpec,
    TokenUsage,
)
from orion.gateway.providers.base import BaseLLMProvider
from orion.gateway.registry import ModelRegistry
from orion.gateway.router import ModelRouter
from orion.settings.models import ModelRoles


class PerModel(BaseLLMProvider):
    def __init__(self, errors: dict[str, Exception], calls: list[str]) -> None:
        self.errors = errors
        self.calls = calls

    async def complete(self, request: LLMRequest) -> LLMResponse:
        raise NotImplementedError

    async def stream(self, request: LLMRequest) -> AsyncIterator[LLMResponseChunk]:  # type: ignore[override]
        self.calls.append(request.model)
        assert request.single_attempt
        if request.model in self.errors:
            raise self.errors[request.model]
        yield LLMResponseChunk(delta="feito")
        yield LLMResponseChunk(is_final=True, stop_reason="end_turn",
                               usage=TokenUsage(prompt_tokens=10, completion_tokens=2))

    @property
    def provider_name(self) -> str:
        return "per-model"


def _gateway(tmp_path: Path, errors: dict[str, Exception], *, billing: str = "free",
             roles: ModelRoles | None = None) -> tuple[AgentGateway, list[str], ModelPolicy]:
    registry = ModelRegistry()
    calls: list[str] = []
    provider = PerModel(errors, calls)

    def available(spec: ModelSpec) -> bool:
        return not spec.id.startswith("claude-")  # só OpenRouter

    policy = ModelPolicy(registry, available=available, billing=billing, roles=roles)  # type: ignore[arg-type]
    router = ModelRouter(registry=registry)
    router.set_policy(policy)
    gateway = AgentGateway(
        registry=registry, router=router, provider_factory=lambda spec: provider,
        ledger=CostLedger(db_path=tmp_path / "metrics.db", registry=registry), budget=None,
        available=available, profiles=dict, session_id=lambda: "sess", policy=policy,
    )
    return gateway, calls, policy


async def _run(gateway: AgentGateway, tier: str = "balanced") -> str:
    model = gateway.resolve(tier=tier, mutating=False)
    llm = gateway.make_llm(model, agent_id="a1", origin="subagent", max_tokens=100, on_usage=lambda *a: None)
    turn = await llm(system="s", messages=[], tools=[])
    return turn.text


async def test_rate_limit_moves_to_the_next_free_model(tmp_path: Path) -> None:
    gateway, calls, policy = _gateway(tmp_path, {"nvidia/nemotron-3.5-super-vl:free": RateLimitError("429")})
    assert await _run(gateway) == "feito"
    assert calls == ["nvidia/nemotron-3.5-super-vl:free", "google/gemma-4-31b-it:free"]
    assert policy.cooldown_until("nvidia/nemotron-3.5-super-vl:free") is not None


async def test_the_switch_sticks_for_the_next_turns(tmp_path: Path) -> None:
    gateway, calls, _ = _gateway(tmp_path, {"nvidia/nemotron-3.5-super-vl:free": RateLimitError("429")})
    model = gateway.resolve(tier="balanced", mutating=False)
    llm = gateway.make_llm(model, agent_id="a1", origin="subagent", max_tokens=100, on_usage=lambda *a: None)
    await llm(system="s", messages=[], tools=[])
    await llm(system="s", messages=[], tools=[])
    assert calls[-1] == "google/gemma-4-31b-it:free"


async def test_never_downgrades_to_a_fast_model(tmp_path: Path) -> None:
    errors: dict[str, Exception] = {
        "nvidia/nemotron-3.5-super-vl:free": RateLimitError("429"),
        "google/gemma-4-31b-it:free": ProviderAPIError("x is not a valid model ID", 400),
    }
    gateway, calls, _ = _gateway(tmp_path, errors)
    with pytest.raises(ChainExhausted) as info:
        await _run(gateway)
    message = str(info.value)
    assert "super-vl:free (429)" in message and "gemma-4-31b-it:free (gone)" in message
    assert "nvidia/nemotron-3.5-lightning:free" not in calls  # tier FAST: seria downgrade


async def test_free_mode_never_falls_to_paid(tmp_path: Path) -> None:
    roles = ModelRoles(subagent={"heavy": ["nvidia/nemotron-3-ultra-550b-a55b:free", "anthropic/claude-opus-5.5"]})
    gateway, calls, _ = _gateway(tmp_path, {"nvidia/nemotron-3-ultra-550b-a55b:free": RateLimitError("429")},
                                 roles=roles)
    with pytest.raises(ChainExhausted):
        await _run(gateway, "heavy")
    assert "anthropic/claude-opus-5.5" not in calls


async def test_other_errors_are_not_swallowed(tmp_path: Path) -> None:
    gateway, calls, _ = _gateway(tmp_path, {"nvidia/nemotron-3.5-super-vl:free": ProviderAPIError("bad key", 401)})
    with pytest.raises(ProviderAPIError):
        await _run(gateway)
    assert calls == ["nvidia/nemotron-3.5-super-vl:free"]


async def test_resolve_skips_models_in_cooldown(tmp_path: Path) -> None:
    gateway, _, policy = _gateway(tmp_path, {})
    policy.report_failure("subagent", "nvidia/nemotron-3.5-super-vl:free", RateLimitError("429"))
    model = gateway.resolve(tier="balanced", mutating=False)
    assert model.model_id == "google/gemma-4-31b-it:free"
