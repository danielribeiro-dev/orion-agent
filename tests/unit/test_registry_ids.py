"""Todo ID do OpenRouter no registro e nas cadeias existe no catálogo de 20/11/2026 (RR-04, CA-29)."""

from __future__ import annotations

import json
from pathlib import Path

from orion.gateway.model_policy import FREE_CHAINS, FREE_SUBAGENT, PAID_CHAINS, PAID_SUBAGENT
from orion.gateway.models import ProviderName
from orion.gateway.registry import ModelRegistry
from orion.gateway.router import DEFAULT_TIER_MODELS

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "openrouter_models_20261120.json"
CATALOG = {m["id"] for m in json.loads(FIXTURE.read_text(encoding="utf-8"))["data"]}


def test_every_openrouter_id_in_the_registry_exists() -> None:
    registry = ModelRegistry()
    missing = [m.id for m in registry.all_models() if m.provider == ProviderName.OPENROUTER and m.id not in CATALOG]
    assert missing == []


def test_native_models_point_to_dotted_openrouter_slugs() -> None:
    for spec in ModelRegistry().all_models():
        if spec.openrouter_id:
            assert spec.openrouter_id in CATALOG, spec.openrouter_id


def test_default_tiers_and_policy_chains_exist() -> None:
    chains = [*FREE_CHAINS.values(), *FREE_SUBAGENT.values(), *PAID_CHAINS.values(), *PAID_SUBAGENT.values()]
    ids = {i for chain in chains for i in chain} | set(DEFAULT_TIER_MODELS.values())
    assert ids - CATALOG == set()


def test_free_chains_only_hold_free_models_with_tools() -> None:
    registry = ModelRegistry()
    for chain in [*FREE_CHAINS.values(), *FREE_SUBAGENT.values()]:
        for model_id in chain:
            spec = registry.require(model_id)
            assert spec.is_free and spec.supports_tool_use and model_id.endswith(":free")
            assert "preview" not in model_id
