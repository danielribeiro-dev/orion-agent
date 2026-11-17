"""Core da memória: ordem, teto com corte por prioridade e congelamento (v0.5.3 Sprint 4, ADR-050)."""

from __future__ import annotations

from pathlib import Path

import pytest

from orion.core.engine import compose_system
from orion.memory.core_block import CORE_TOKEN_BUDGET, CoreBlock, estimate_tokens
from orion.memory.facts_store import FactsStore
from orion.memory.models import FactCategory, FactEntry, FactScope, FactStatus


@pytest.fixture
def store(tmp_path: Path) -> FactsStore:
    s = FactsStore(tmp_path / "facts.db")
    s.initialize()
    yield s
    s.close()


def confirmed(store: FactsStore, key: str, value: str, **kw: object) -> FactEntry:
    return store.upsert(FactEntry(key=key, value=value, status=FactStatus.CONFIRMED, source="user", **kw))  # type: ignore[arg-type]


class TestCore:
    def test_defaults_without_facts(self) -> None:
        text = CoreBlock(None).render()
        assert text.startswith("<orion_core>") and text.endswith("</orion_core>")
        assert 'Address him as "Senhor"' in text and "pt-BR" in text and "memorize" in text

    def test_order_identity_directives_global_project(self, store: FactsStore) -> None:
        confirmed(store, "user.call_sign", "Chefe")
        confirmed(store, "user.name", "Daniel Ribeiro")
        confirmed(store, "editor", "neovim")
        confirmed(store, "respostas", "Respostas curtas, sem tabela.", category=FactCategory.DIRECTIVE)
        confirmed(store, "deploy", "Rode os testes antes do deploy.", category="directive", trigger="deploy")
        confirmed(store, "test_cmd", "pytest -q", scope=FactScope.PROJECT, scope_ref="/w/a")
        confirmed(store, "other_cmd", "npm test", scope=FactScope.PROJECT, scope_ref="/w/b")
        store.upsert(FactEntry(key="provisorio", value="talvez"))  # PROVISIONAL fica de fora
        text = CoreBlock(store, project="/w/a").render()
        assert 'User: Daniel Ribeiro. Address him as "Chefe"' in text
        order = [text.index(s) for s in ("Standing directives", "About the user", "This project (/w/a)")]
        assert order == sorted(order)
        assert "- Respostas curtas, sem tabela." in text
        assert 'when the request mentions "deploy": Rode os testes antes do deploy.' in text
        assert "- editor: neovim" in text and "- test_cmd: pytest -q" in text
        assert "npm test" not in text and "talvez" not in text

    def test_budget_cuts_global_before_project_and_directives(self, store: FactsStore) -> None:
        confirmed(store, "regra", "Sempre em PT-BR.", category="DIRECTIVE")
        confirmed(store, "proj", "decisão do projeto", scope=FactScope.PROJECT, scope_ref="/w")
        for n in range(200):
            confirmed(store, f"global_{n}", "valor longo " * 12)
        core = CoreBlock(store, project="/w")
        snap = core.snapshot
        assert estimate_tokens(snap.text) <= CORE_TOKEN_BUDGET and snap.dropped > 0
        assert "Sempre em PT-BR." in snap.text and "decisão do projeto" in snap.text

    def test_frozen_until_refresh(self, store: FactsStore) -> None:
        core = CoreBlock(store)
        first = core.render()
        confirmed(store, "editor", "helix")
        assert core.render() == first  # congelado (cache de prompt)
        assert "helix" in core.refresh().text and core.fact_ids

    def test_engine_uses_the_core_as_the_memory_layer(self, store: FactsStore) -> None:
        confirmed(store, "user.call_sign", "Chefe")
        system = compose_system(manifest_generator=CoreBlock(store))
        assert "<orion_core>" in system and '"Chefe"' in system and "COGNITIVE_MANIFEST" not in system
