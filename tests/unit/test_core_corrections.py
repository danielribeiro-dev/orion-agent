"""Desfazer que pega (Sprint 4.1B, RR-06, CA-32): o core diz o que o Senhor desfez e o recall não o
traz de volta. Caso da rodada real: "pode me chamar de Chefe", desfeito, voltou depois de reiniciar."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from orion.memory.auto_recall import is_superseded, undone_patterns
from orion.memory.core_block import CORRECTIONS_TOKEN_BUDGET, CoreBlock, estimate_tokens
from orion.memory.facts_store import FactsStore
from orion.memory.models import FactEntry, FactStatus


@pytest.fixture
def store(tmp_path: Path) -> Iterator[FactsStore]:
    s = FactsStore(tmp_path / "facts.db")
    s.initialize()
    yield s
    s.close()


def _confirmed(store: FactsStore, key: str, value: str) -> FactEntry:
    return store.upsert(FactEntry(key=key, value=value, status=FactStatus.CONFIRMED, source="user"))


def _age(store: FactsStore, key: str, days: int) -> None:
    when = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    with sqlite3.connect(store.path) as conn:
        conn.execute("UPDATE facts SET updated_at = ? WHERE key = ?", (when, key))


class TestCoreCorrections:
    def test_undone_fact_is_named_in_the_core(self, store: FactsStore) -> None:
        _confirmed(store, "address_user_as", "Chefe")
        assert 'Address him as "Chefe"' in CoreBlock(store).render()  # apelido da chave vale como tratamento
        store.deprecate("address_user_as", source="user")
        text = CoreBlock(store).render()
        assert 'Address him as "Senhor"' in text
        assert "Corrected by the user" in text and "- not: address_user_as = Chefe (undone on" in text
        assert "About the user" not in text

    def test_reaffirmed_value_is_not_a_correction(self, store: FactsStore) -> None:
        _confirmed(store, "editor", "Neovim")
        store.deprecate("editor", source="user")
        _confirmed(store, "editor", "Neovim")  # o Senhor voltou atrás
        assert "not: editor" not in CoreBlock(store).render()

    def test_only_user_undos_within_30_days(self, store: FactsStore) -> None:
        store.upsert(FactEntry(key="inferido", value="talvez", status=FactStatus.PROVISIONAL, source="steward"))
        store.deprecate("inferido")  # descartado pelo Mordomo: não é correção do Senhor
        _confirmed(store, "antigo", "valor velho")
        store.deprecate("antigo", source="user")
        _age(store, "antigo", 31)
        text = CoreBlock(store).render()
        assert "Corrected by the user" not in text

    def test_corrections_have_their_own_ceiling_and_come_first(self, store: FactsStore) -> None:
        for n in range(40):
            _confirmed(store, f"chave{n}", f"valor desfeito numero {n} " * 3)
            store.deprecate(f"chave{n}", source="user")
        _confirmed(store, "fica", "fato vigente")
        text = CoreBlock(store).render()
        section = text.split("Corrected by the user", 1)[1].split("\n- ", 1)[1].split("\nAbout", 1)[0]
        assert estimate_tokens(section) <= CORRECTIONS_TOKEN_BUDGET
        assert text.index("Corrected by the user") < text.index("About the user")
        assert "- fica: fato vigente" in text

    def test_identity_alias_newest_wins(self, store: FactsStore) -> None:
        _confirmed(store, "user.call_sign", "Mestre")
        _age(store, "user.call_sign", 2)
        _confirmed(store, "address_user_as", "Daniel")
        assert 'Address him as "Daniel"' in CoreBlock(store).render()


class TestRecallSuperseded:
    def test_snippets_before_the_undo_are_superseded(self, store: FactsStore) -> None:
        _confirmed(store, "address_user_as", "Chefe")
        store.deprecate("address_user_as", source="user")
        undone = undone_patterns(store)
        before = datetime.now(UTC) - timedelta(hours=1)
        after = datetime.now(UTC) + timedelta(hours=1)
        assert is_superseded("Pedido: Pode me chamar de Chefe Resposta: Entendido, Chefe.", before, undone)
        assert is_superseded("entendido, CHEFE", None, undone)  # sem data: conservador
        assert not is_superseded("Chefe de cozinha", after, undone)  # depois do desfazer: vale
        assert not is_superseded("O chefão chegou", before, undone)  # palavra inteira
        naive = datetime.utcnow() - timedelta(hours=1)  # noqa: DTZ003 - VectorRecord usa utcnow ingênuo
        assert is_superseded("Sim, Chefe.", naive, undone)

    def test_short_values_never_match(self, store: FactsStore) -> None:
        _confirmed(store, "flag", "s")
        store.deprecate("flag", source="user")
        assert undone_patterns(store) == []

    def test_no_store_no_patterns(self) -> None:
        assert undone_patterns(None) == [] and not is_superseded("Chefe", None, [])
