"""Funções de segundo plano não insistem (ADR-053, Sprint 4.1A, CA-27/30/31).

Mordomo e classificador: uma tentativa por candidato, cooldown em 429, ID morto marcado ``gone``,
cadeia esgotada mostra ``<função> ✖`` na barra. Em modo free, nenhum modelo pago é chamado.
"""

from __future__ import annotations

import io
import sqlite3
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from rich.console import Console

from orion.gateway.errors import ProviderAPIError, RateLimitError
from orion.gateway.models import LLMRequest, LLMResponse, LLMResponseChunk, ModelSpec, TokenUsage
from orion.gateway.providers.base import BaseLLMProvider
from orion.gateway.providers.openrouter import OpenRouterProvider
from orion.settings.models import ModelRoles
from orion.tui.session import AgentSession
from orion.tui.status_bar import SessionStatusBar
from orion.tui.theme import get_orion_theme


class PerModel(BaseLLMProvider):
    """Provider por modelo: ``errors[id]`` falha; os demais respondem ``ok``."""

    def __init__(self, spec: ModelSpec, errors: dict[str, Exception], calls: list[LLMRequest]) -> None:
        self.spec = spec
        self.errors = errors
        self.calls = calls

    async def complete(self, request: LLMRequest) -> LLMResponse:
        raise NotImplementedError

    async def stream(self, request: LLMRequest) -> AsyncIterator[LLMResponseChunk]:  # type: ignore[override]
        self.calls.append(request)
        if request.model in self.errors:
            raise self.errors[request.model]
        yield LLMResponseChunk(delta='{"ops": []}')
        yield LLMResponseChunk(is_final=True, usage=TokenUsage(prompt_tokens=100, completion_tokens=10))

    @property
    def provider_name(self) -> str:
        return "per-model"


@pytest.fixture
def build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    def _build(errors: dict[str, Exception], billing: str = "free") -> tuple[AgentSession, list[LLMRequest]]:
        calls: list[LLMRequest] = []
        session = AgentSession(
            status_bar=SessionStatusBar(),
            console=Console(file=io.StringIO(), width=110, theme=get_orion_theme()),
            workspace=tmp_path,
            home=tmp_path / "home",
            provider_factory=lambda spec: PerModel(spec, errors, calls),
            ask_pep=None,
        )
        session.model_policy.configure(billing=billing, roles=ModelRoles())  # type: ignore[arg-type]
        return session, calls

    return _build


def _origins(home: Path) -> list[tuple[str, str, float]]:
    with sqlite3.connect(home / "metrics.db") as conn:
        return list(conn.execute("SELECT origin, model, cost_usd FROM token_ledger ORDER BY timestamp"))


async def test_steward_skips_a_rate_limited_model_once(build, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    session, calls = build({"nvidia/nemotron-3.5-super-vl:free": RateLimitError("429 saturado")})
    text = await session._steward_model("sys", "delta")
    assert text == '{"ops": []}'
    assert [c.model for c in calls] == ["nvidia/nemotron-3.5-super-vl:free", "nvidia/nemotron-3.5-lightning:free"]
    assert all(c.single_attempt for c in calls)  # uma tentativa por candidato, sem backoff
    assert _origins(tmp_path / "home") == [("memory", "nvidia/nemotron-3.5-lightning:free", 0.0)]
    assert session.model_policy.cooldown_until("nvidia/nemotron-3.5-super-vl:free") is not None
    calls.clear()
    await session._steward_model("sys", "delta 2")
    assert [c.model for c in calls] == ["nvidia/nemotron-3.5-lightning:free"]  # cooldown pulou o primeiro
    assert session.status_bar.roles_down == []


async def test_invalid_model_id_is_marked_gone(build) -> None:  # type: ignore[no-untyped-def]
    invalid = ProviderAPIError('OpenRouter unexpected status 400: "x is not a valid model ID"', 400)
    session, calls = build({"nvidia/nemotron-3.5-lightning:free": invalid})
    assert await session._classifier_model("sys", "cmd")
    states = {link.model_id: link.state for link in session.model_policy.inspect("classifier")}
    assert states["nvidia/nemotron-3.5-lightning:free"] == "gone"
    assert [c.model for c in calls] == ["nvidia/nemotron-3.5-lightning:free", "nvidia/nemotron-3.5-super-vl:free"]


async def test_exhausted_chain_defers_and_shows_the_marker(build) -> None:  # type: ignore[no-untyped-def]
    errors: dict[str, Exception] = {
        "nvidia/nemotron-3.5-lightning:free": RateLimitError("429"),
        "nvidia/nemotron-3.5-super-vl:free": RateLimitError("429"),
        "google/gemma-4-26b-a4b-it:free": ProviderAPIError("boom", 502),
    }
    session, _ = build(errors)
    with pytest.raises(RuntimeError, match="classificador sem modelo"):
        await session._classifier_model("sys", "cmd")
    assert session.status_bar.roles_down == ["classificador"]
    segments = "".join(text for _, text in session.status_bar.status_segments(60))
    assert "classificador ✖" in segments  # nunca some por largura
    errors.clear()
    session.model_policy._cooldown.clear()
    assert await session._classifier_model("sys", "cmd")
    assert session.status_bar.roles_down == []


async def test_free_mode_never_calls_a_paid_model(build, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    every_free = {
        "google/gemma-4-31b-it:free", "nvidia/nemotron-3.5-super-vl:free",
        "nvidia/nemotron-3.5-lightning:free", "google/gemma-4-26b-a4b-it:free",
    }
    session, calls = build({m: RateLimitError("429") for m in every_free})
    with pytest.raises(RuntimeError):
        await session._steward_model("sys", "delta")
    assert {c.model for c in calls} == every_free
    assert session.status_bar.roles_down == ["memória"]
    assert _origins(tmp_path / "home") == []


async def test_paid_mode_uses_the_paid_chain(build, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    session, calls = build({}, billing="paid")
    await session._steward_model("sys", "delta")
    assert calls[0].model == "anthropic/claude-haiku-5.5"  # sem chave Anthropic: Haiku 5.5 pelo OpenRouter
    [(origin, model, cost)] = _origins(tmp_path / "home")
    assert (origin, model) == ("memory", "anthropic/claude-haiku-5.5") and cost > 0


async def test_steward_model_setting_goes_first(build, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    session, calls = build({})
    session.settings.effective.memory.steward_model = "google/gemma-4-26b-a4b-it:free"
    await session._steward_model("sys", "delta")
    assert calls[0].model == "google/gemma-4-26b-a4b-it:free"


def test_openrouter_single_attempt_policy() -> None:
    provider = OpenRouterProvider(api_key="k")
    request = LLMRequest(model="google/gemma-4-31b-it:free", messages=[])
    assert provider._retry_policy(request).max_attempts > 1
    assert provider._retry_policy(request.model_copy(update={"single_attempt": True})).max_attempts == 1


async def test_background_calls_disable_reasoning_on_openrouter(build) -> None:  # type: ignore[no-untyped-def]
    session, calls = build({})
    await session._classifier_model("sys", "cmd")
    await session._steward_model("sys", "delta")
    assert all(c.extra_params.get("reasoning") == {"enabled": False} for c in calls)
