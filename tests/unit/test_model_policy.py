"""Política de modelos por função (ADR-053, Sprint 4.1A, CA-27/28/30)."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from orion.gateway.catalog import ModelCatalog
from orion.gateway.errors import ProviderAPIError, RateLimitError
from orion.gateway.model_policy import (
    COOLDOWN,
    FREE_CHAINS,
    FREE_SUBAGENT,
    ModelPolicy,
    is_invalid_model_error,
)
from orion.gateway.models import ComplexityTier, ModelSpec, ProviderName
from orion.gateway.registry import ModelRegistry
from orion.settings.loader import merge
from orion.settings.models import ModelRoles, ModelsSettings, Settings

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "openrouter_models_20261120.json"
NOW = datetime(2026, 11, 21, 0, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def _openrouter_only(spec: ModelSpec) -> bool:
    return spec.is_local or spec.provider == ProviderName.OPENROUTER


def _policy(billing: str = "free", *, catalog: ModelCatalog | None = None, roles: ModelRoles | None = None,
            available=_openrouter_only, clock: Clock | None = None) -> ModelPolicy:  # type: ignore[no-untyped-def]
    return ModelPolicy(
        ModelRegistry(), available=available, billing=billing,  # type: ignore[arg-type]
        roles=roles, catalog=catalog, clock=clock or Clock(),
    )


@pytest.fixture
def catalog(tmp_path: Path) -> ModelCatalog:
    path = tmp_path / "c.json"
    shutil.copy(FIXTURE, path)
    return ModelCatalog(path, clock=lambda: NOW)


class TestFreeInvariant:
    @pytest.mark.parametrize("role", ["memory", "classifier"])
    def test_free_roles_only_get_free_models(self, role: str) -> None:
        chain = _policy("free").chain(role)  # type: ignore[arg-type]
        assert chain and all(s.is_free for s in chain)
        assert [s.id for s in chain] == FREE_CHAINS[role]

    @pytest.mark.parametrize("tier", list(ComplexityTier))
    def test_free_subagents_only_get_free_models(self, tier: ComplexityTier) -> None:
        chain = _policy("free").chain("subagent", tier)
        assert [s.id for s in chain] == FREE_SUBAGENT[tier]

    def test_paid_ids_in_roles_are_ignored_in_free_mode(self) -> None:
        roles = ModelRoles(memory=["anthropic/claude-haiku-5.5", "google/gemma-4-31b-it:free"])
        policy = _policy("free", roles=roles)
        states = {link.model_id: link.state for link in policy.inspect("memory")}
        assert states["anthropic/claude-haiku-5.5"] == "paid_in_free"
        assert [s.id for s in policy.chain("memory")] == ["google/gemma-4-31b-it:free"]


class TestPaidAndOverrides:
    def test_paid_puts_paid_first_and_keeps_free_as_tail(self) -> None:
        ids = _policy("paid").configured("memory")
        assert ids[:3] == ["claude-haiku-5-5", "anthropic/claude-haiku-5.5", "deepseek/deepseek-v4.1-flash"]
        assert ids[3:] == FREE_CHAINS["memory"]

    def test_paid_without_anthropic_key_uses_openrouter(self) -> None:
        chain = _policy("paid").chain("classifier")
        assert chain[0].id == "anthropic/claude-haiku-5.5"

    def test_native_first_with_anthropic_key(self) -> None:
        chain = _policy("paid", available=lambda s: True).chain("subagent", ComplexityTier.HEAVY)
        assert chain[0].id == "claude-opus-5-5"

    def test_roles_override_the_default(self) -> None:
        roles = ModelRoles(classifier=["google/gemma-4-26b-a4b-it:free"],
                           subagent={"balanced": ["nvidia/nemotron-3.5-super-vl:free"]})
        policy = _policy("paid", roles=roles)
        assert policy.configured("classifier") == ["google/gemma-4-26b-a4b-it:free"]
        assert policy.configured("subagent", ComplexityTier.BALANCED) == ["nvidia/nemotron-3.5-super-vl:free"]
        assert policy.configured("subagent", ComplexityTier.FAST)[0] == "claude-haiku-5-5"

    def test_unknown_and_incapable_candidates(self) -> None:
        roles = ModelRoles(memory=["nao/existe:free", "nvidia/nemotron-3.5-lightning:free"])
        states = [link.state for link in _policy("free", roles=roles).inspect("memory")]
        assert states == ["unknown_id", "ok"]  # lightning tem tools: serve ao Mordomo
        no_tools = ModelSpec(id="x/no-tools:free", name="x", provider=ProviderName.OPENROUTER, context_window=8192,
                             cost_input_m=0, cost_output_m=0, supports_tool_use=False, supports_json=False)
        policy = _policy("free", roles=ModelRoles(memory=["x/no-tools:free"],
                                                  subagent={"fast": ["x/no-tools:free"]}))
        policy.registry.add(no_tools)
        assert policy.inspect("memory")[0].state == "incapable"
        assert policy.inspect("subagent", ComplexityTier.FAST)[0].state == "incapable"

    def test_no_key_is_reported(self) -> None:
        policy = _policy("free", available=lambda s: False)
        assert {link.state for link in policy.inspect("memory")} == {"no_key"}
        assert not policy.has_model("memory")


class TestFailures:
    def test_rate_limit_puts_the_model_in_a_shared_cooldown(self) -> None:
        clock = Clock()
        policy = _policy("free", clock=clock)
        reason = policy.report_failure("memory", "nvidia/nemotron-3.5-super-vl:free", RateLimitError("429"))
        assert reason == "429"
        assert policy.chain("memory")[0].id == "nvidia/nemotron-3.5-lightning:free"
        assert policy.chain("subagent", ComplexityTier.BALANCED)[0].id == "google/gemma-4-31b-it:free"  # compartilhado
        assert policy.cooldown_until("nvidia/nemotron-3.5-super-vl:free") == NOW + COOLDOWN
        assert "429" in policy.last_error["memory"]
        clock.now += COOLDOWN + timedelta(seconds=1)
        assert policy.chain("memory")[0].id == "nvidia/nemotron-3.5-super-vl:free"
        policy.report_success("memory")
        assert "memory" not in policy.last_error

    def test_invalid_id_marks_gone(self, catalog: ModelCatalog) -> None:
        policy = _policy("free", catalog=catalog)
        exc = ProviderAPIError('OpenRouter unexpected status 400: {"message":"x is not a valid model ID"}', 400)
        assert is_invalid_model_error(exc)
        assert policy.report_failure("loop", "google/gemma-4-26b-a4b-it:free", exc) == "gone"
        assert catalog.status("google/gemma-4-26b-a4b-it:free") == "gone"
        assert "subagent" in policy.last_error  # loop herda a função subagent
        assert policy.report_failure("classifier", "x", ProviderAPIError("boom", 500)) == "erro"
        assert not is_invalid_model_error(ProviderAPIError("is not a valid model ID", 401))
        assert not is_invalid_model_error(ValueError("not a valid model id"))

    def test_catalog_gone_leaves_the_chain(self, catalog: ModelCatalog) -> None:
        policy = _policy("paid", catalog=catalog, roles=ModelRoles(memory=["google/gemini-2.0-flash"]))
        policy.registry.add(ModelSpec(id="google/gemini-2.0-flash", name="velho", provider=ProviderName.OPENROUTER,
                                      context_window=8192, cost_input_m=0.1, cost_output_m=0.4))
        assert policy.inspect("memory")[0].state == "gone"


class TestDynamicSpecs:
    def test_id_only_in_the_catalog_is_usable_and_priced(self, catalog: ModelCatalog) -> None:
        policy = _policy("paid", catalog=catalog, roles=ModelRoles(classifier=["google/gemini-3.1-flash-lite"]))
        [spec] = policy.chain("classifier")
        assert spec.id == "google/gemini-3.1-flash-lite" and spec.cost_input_m == 0.25
        assert policy.registry.get("google/gemini-3.1-flash-lite") is spec  # o ledger consegue precificar


class TestSettings:
    def test_billing_alias_and_merge(self) -> None:
        assert ModelsSettings().effective_billing == "paid"
        assert ModelsSettings(prefer_free=True).effective_billing == "free"
        assert ModelsSettings(prefer_free=True, billing="paid").effective_billing == "paid"
        base = Settings.model_validate({"models": {"prefer_free": True, "roles": {"memory": ["a:free"]}}})
        top = Settings.model_validate({"models": {"billing": "paid", "roles": {"subagent": {"fast": ["b"]}}}})
        merged = merge([base, top])
        assert merged.models.effective_billing == "paid"
        assert merged.models.roles.memory == ["a:free"] and merged.models.roles.subagent == {"fast": ["b"]}
        assert top.models.is_set() and top.has_risky_content()

    def test_settings_json_round_trip(self) -> None:
        raw = {"models": {"billing": "free", "roles": {"classifier": ["nvidia/nemotron-3.5-lightning:free"]}}}
        parsed = Settings.model_validate(json.loads(json.dumps(raw)))
        assert parsed.models.billing == "free" and parsed.models.roles.classifier
