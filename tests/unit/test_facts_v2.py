"""Fatos v2: migração, linhagem bitemporal, escopo, FTS e evidência (v0.5.3 Sprint 4, M-11)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from orion.memory.facts_store import FactPoisoningAttempt, FactsStore
from orion.memory.models import FactEntry, FactScope, FactStatus


@pytest.fixture
def store(tmp_path: Path) -> FactsStore:
    s = FactsStore(tmp_path / "facts.db")
    s.initialize()
    yield s
    s.close()


def fact(key: str, value: str, status: FactStatus = FactStatus.PROVISIONAL, **kw: object) -> FactEntry:
    return FactEntry(key=key, value=value, status=status, **kw)  # type: ignore[arg-type]


def make_v1(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE facts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL UNIQUE, value TEXT NOT NULL,
            category TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'INFERRED', confidence REAL NOT NULL DEFAULT 0.5,
            source TEXT NOT NULL DEFAULT 'agent', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE INDEX idx_facts_status ON facts(status);
        CREATE INDEX idx_facts_category ON facts(category);
        """
    )
    rows = [
        ("user.call_sign", "Senhor", "USER_PREFERENCE", "CONFIRMED", 1.0, "user"),
        ("db_engine", "postgres", "INFRASTRUCTURE", "INFERRED", 0.6, "agent"),
        ("old_thing", "x", "CODING_STANDARD", "DEPRECATED", 0.5, "agent"),
    ]
    for key, value, category, status, confidence, source in rows:
        conn.execute(
            "INSERT INTO facts (key, value, category, status, confidence, source, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, '2026-11-01T10:00:00', '2026-11-02T10:00:00')",
            (key, value, category, status, confidence, source),
        )
    conn.commit()
    conn.close()


class TestMigration:
    def test_v1_is_migrated_with_backup_and_idempotent(self, tmp_path: Path) -> None:
        path = tmp_path / "facts.db"
        make_v1(path)
        store = FactsStore(path)
        store.initialize()
        backup = tmp_path / "backup" / "v0.5.2" / "facts.db"
        assert backup.exists() and oct(backup.stat().st_mode & 0o777) == "0o600"
        call = store.get("user.call_sign")
        assert call is not None and call.status == FactStatus.CONFIRMED and call.source == "user"
        db = store.get("db_engine")
        assert db is not None and db.status == FactStatus.PROVISIONAL and db.source == "import"
        assert db.scope == FactScope.GLOBAL and db.valid_from == datetime(2026, 11, 1, 10, tzinfo=UTC)
        old = store.get("old_thing")
        assert old is not None and old.status == FactStatus.DEPRECATED and old.valid_to is not None
        assert store.meta("schema_version") == "2"
        store.close()
        again = FactsStore(path)
        again.initialize()  # segunda abertura não migra de novo nem perde nada
        assert again.count() == 3 and again.search_text("senhor")[0].key == "user.call_sign"
        again.close()

    def test_inferred_is_an_alias_of_provisional(self) -> None:
        assert FactStatus.INFERRED is FactStatus.PROVISIONAL
        assert FactStatus("INFERRED") is FactStatus.PROVISIONAL


class TestLineage:
    def test_new_value_supersedes_and_nothing_is_deleted(self, store: FactsStore) -> None:
        first = store.upsert(fact("db_engine", "Postgres 15", FactStatus.CONFIRMED, source="user"))
        second = store.upsert(fact("db_engine", "Postgres 16", FactStatus.CONFIRMED, source="user"))
        assert second.supersedes == first.id and second.valid_to is None
        old = store.get_by_id(int(first.id or 0))
        assert old is not None and old.superseded_by == second.id and old.valid_to is not None
        assert [f.value for f in store.history("db_engine")] == ["Postgres 15", "Postgres 16"]
        assert store.count() == 1 and store.get("db_engine").value == "Postgres 16"  # type: ignore[union-attr]

    def test_same_value_reinforces_in_place(self, store: FactsStore) -> None:
        first = store.upsert(fact("editor", "neovim", confidence=0.4))
        again = store.upsert(fact("editor", "neovim", FactStatus.CONFIRMED, confidence=0.9, source="user"))
        assert again.id == first.id and again.status == FactStatus.CONFIRMED and again.confidence == 0.9
        assert again.source == "user" and len(store.history("editor")) == 1

    def test_inference_never_overwrites_confirmed_nor_revives_deprecated(self, store: FactsStore) -> None:
        store.upsert(fact("lang", "pt-BR", FactStatus.CONFIRMED, source="user"))
        with pytest.raises(FactPoisoningAttempt):
            store.upsert(fact("lang", "en"))
        store.upsert(fact("tabs", "spaces"))
        assert store.deprecate("tabs", source="user")
        with pytest.raises(FactPoisoningAttempt):
            store.upsert(fact("tabs", "spaces"))
        revived = store.upsert(fact("tabs", "tabs", FactStatus.CONFIRMED, source="user"))  # o Senhor pode
        assert revived.status == FactStatus.CONFIRMED and revived.supersedes is not None

    def test_scopes_keep_separate_heads(self, store: FactsStore) -> None:
        store.upsert(fact("test_cmd", "pytest", scope=FactScope.PROJECT, scope_ref="/w/a"))
        store.upsert(fact("test_cmd", "npm test", scope=FactScope.PROJECT, scope_ref="/w/b"))
        assert store.count() == 2
        assert store.get("test_cmd", scope_ref="/w/b").value == "npm test"  # type: ignore[union-attr]
        found = store.search_text("test", scope_refs=("/w/a",))
        assert [f.value for f in found] == ["pytest"]

    def test_times_are_timezone_aware(self, store: FactsStore) -> None:
        saved = store.upsert(fact("k", "v"))
        assert saved.created_at.tzinfo is not None and saved.valid_from is not None and saved.valid_from.tzinfo is not None


class TestSearchAndEvidence:
    def test_fts_ignores_accents_and_superseded_versions(self, store: FactsStore) -> None:
        store.upsert(fact("user.city", "São Paulo", FactStatus.CONFIRMED, source="user"))
        store.upsert(fact("user.city", "Campinas", FactStatus.CONFIRMED, source="user"))
        assert [f.value for f in store.search_text("cidade campinas user city")] == ["Campinas"]
        assert store.search_text("sao paulo") == []
        assert store.search_text("ab") == [] and store.search_text('"; DROP TABLE facts; --') == []

    def test_promotion_counts_distinct_user_sessions_only(self, store: FactsStore) -> None:
        saved = store.upsert(fact("prefers_short_answers", "sim"))
        fid = int(saved.id or 0)
        store.add_evidence(fid, "s1", "user_msg", "s1:3")
        store.add_evidence(fid, "s1", "user_msg", "s1:9")  # mesma sessão não conta duas vezes
        store.add_evidence(fid, "s2", "signal", "sig:1")  # sinal sozinho não promove
        store.add_evidence(fid, "s3", "tool_obs", "obs:1")
        assert not store.promote_if_earned(fid)
        store.add_evidence(fid, "s2", "user_msg", "s2:1")
        assert not store.add_evidence(fid, "s2", "user_msg", "s2:1")  # idempotente
        assert not store.promote_if_earned(fid)
        store.add_evidence(fid, "s3", "user_msg", "s3:4")
        assert store.promote_if_earned(fid)
        promoted = store.get_by_id(fid)
        assert promoted is not None and promoted.status == FactStatus.CONFIRMED and promoted.evidence_count == 6
        with pytest.raises(ValueError):
            store.add_evidence(fid, "s3", "web", "x")
