"""
O.R.I.O.N — Fatos v2 (v0.5.3 Sprint 4, ADR-050; v0.2.0 Sprint 3 na origem)

Fatos estruturados com escopo, proveniência e tempo, sem apagar nada (ADR-027):

* **Linhagem bitemporal:** mudar o valor de um fato SUPERA a versão anterior: ela ganha
  ``valid_to`` e ``superseded_by``; a nova aponta para ela em ``supersedes``. A "cabeça" de cada
  linhagem (``superseded_by IS NULL``) é o que listagens e contagens enxergam.
* **Escopo:** ``global`` (o Senhor), ``org``, ``project`` (``scope_ref`` = workspace), ``device``.
* **Anti-poisoning (ADR-013):** PROVISIONAL (inferência) nunca sobrescreve CONFIRMED nem
  ressuscita DEPRECATED; ``FactPoisoningAttempt`` bloqueia de forma determinística.
* **Evidência ancorada:** ``fact_evidence`` liga cada fato às falas do Senhor, observações de
  tools e sinais que o sustentam. A promoção a CONFIRMED conta falas do Senhor em sessões
  DISTINTAS nessa tabela, nunca o que um modelo declara.
* **Busca:** FTS5 (``unicode61 remove_diacritics 2``) sobre ``key + value``.

Horas sempre em UTC com fuso (M-11). A migração do esquema v1 é idempotente e faz backup do
banco antes (``~/.orion/backup/v0.5.2/facts.db``).
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from orion.memory.models import FactEntry, FactScope, FactSource, FactStatus, normalize_category

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "2"
PROMOTION_SESSIONS = 3
"""Falas do Senhor em sessões distintas que promovem um PROVISIONAL (ADR-050)."""

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS facts (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    key            TEXT    NOT NULL,
    value          TEXT    NOT NULL,
    category       TEXT    NOT NULL,
    status         TEXT    NOT NULL DEFAULT 'PROVISIONAL',
    confidence     REAL    NOT NULL DEFAULT 0.5,
    source         TEXT    NOT NULL DEFAULT 'steward',
    scope          TEXT    NOT NULL DEFAULT 'global',
    scope_ref      TEXT    NOT NULL DEFAULT '',
    evidence_count INTEGER NOT NULL DEFAULT 0,
    session_id     TEXT,
    trigger        TEXT,
    valid_from     TEXT    NOT NULL,
    valid_to       TEXT,
    supersedes     INTEGER,
    superseded_by  INTEGER,
    created_at     TEXT    NOT NULL,
    updated_at     TEXT    NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_facts_head ON facts(key, scope, scope_ref) WHERE superseded_by IS NULL;
CREATE INDEX IF NOT EXISTS idx_facts_status ON facts(status);
CREATE INDEX IF NOT EXISTS idx_facts_scope ON facts(scope, scope_ref);
CREATE INDEX IF NOT EXISTS idx_facts_category ON facts(category);
CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
    key, value, content='facts', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
    INSERT INTO facts_fts(rowid, key, value) VALUES (new.id, new.key, new.value);
END;
CREATE TRIGGER IF NOT EXISTS facts_ad AFTER DELETE ON facts BEGIN
    INSERT INTO facts_fts(facts_fts, rowid, key, value) VALUES ('delete', old.id, old.key, old.value);
END;
CREATE TRIGGER IF NOT EXISTS facts_au AFTER UPDATE OF key, value ON facts BEGIN
    INSERT INTO facts_fts(facts_fts, rowid, key, value) VALUES ('delete', old.id, old.key, old.value);
    INSERT INTO facts_fts(rowid, key, value) VALUES (new.id, new.key, new.value);
END;
CREATE TABLE IF NOT EXISTS fact_evidence (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    fact_id    INTEGER NOT NULL,
    session_id TEXT    NOT NULL,
    ref_kind   TEXT    NOT NULL,
    ref_id     TEXT    NOT NULL,
    created_at TEXT    NOT NULL,
    UNIQUE(fact_id, ref_kind, ref_id)
);
CREATE INDEX IF NOT EXISTS idx_evidence_fact ON fact_evidence(fact_id);
CREATE TABLE IF NOT EXISTS facts_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

EvidenceKind = str  # "user_msg" | "tool_obs" | "signal"
EVIDENCE_KINDS = frozenset({"user_msg", "tool_obs", "signal"})


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _aware(value: str | None) -> str | None:
    """ISO com fuso; horas antigas sem fuso eram ``utcnow()`` (UTC)."""
    if not value:
        return value
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return value
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.isoformat()


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def fts_match(text: str) -> str:
    """Pergunta livre -> expressão FTS5 segura (qualquer termo com 3+ letras, por prefixo)."""
    words = [w for w in re.findall(r"\w+", text.lower(), flags=re.UNICODE) if len(w) >= 3]
    return " OR ".join(f'"{w}"*' for w in dict.fromkeys(words))


class FactPoisoningAttempt(Exception):
    """Inferência tentando sobrescrever CONFIRMED (ou ressuscitar DEPRECATED): bloqueio duro."""

    def __init__(self, key: str, existing_status: FactStatus) -> None:
        super().__init__(
            f"Anti-poisoning block: cannot overwrite {existing_status.value} key '{key}' "
            f"with a PROVISIONAL (inferred) fact. Current status: {existing_status.value}."
        )
        self.key = key
        self.existing_status = existing_status


class FactsStore:
    """Fatos v2 em SQLite (WAL, parametrizado), com linhagem, escopo e evidência."""

    def __init__(self, db_path: Path, backup_dir: Path | None = None) -> None:
        self._db_path = db_path
        self._backup_dir = backup_dir if backup_dir is not None else db_path.parent / "backup" / "v0.5.2"
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.RLock()  # o Mordomo grava de uma task; a sessão lê no turno

    @property
    def path(self) -> Path:
        return self._db_path

    # ── Ciclo de vida ──

    def initialize(self) -> None:
        """Cria o banco (0600) ou migra o esquema v1 com backup."""
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        existed = self._db_path.exists()
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        if not existed:
            self._db_path.chmod(0o600)
        if self._needs_migration():
            self._migrate_v1()
        self._conn.executescript(_SCHEMA_SQL)
        self._conn.execute(
            "INSERT OR REPLACE INTO facts_meta(key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,)
        )
        self._conn.commit()
        logger.info("FactsStore inicializado em %s", self._db_path)

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    def _db(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("FactsStore is not initialised. Call initialize() first.")
        return self._conn

    def _needs_migration(self) -> bool:
        conn = self._db()
        row = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='facts'").fetchone()
        if row is None:
            return False
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(facts)")}
        return "scope" not in columns

    def _migrate_v1(self) -> None:
        """v1 (key única, INFERRED, hora sem fuso) -> v2. Backup antes, uma única vez."""
        conn = self._db()
        conn.commit()
        backup = self._backup_dir / self._db_path.name
        if not backup.exists():
            self._backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            snapshot = sqlite3.connect(str(backup))
            try:
                conn.backup(snapshot)
            finally:
                snapshot.close()
            backup.chmod(0o600)
        rows = [dict(r) for r in conn.execute("SELECT * FROM facts ORDER BY id")]
        with conn:
            conn.execute("ALTER TABLE facts RENAME TO facts_v1")
            for index in ("idx_facts_status", "idx_facts_category"):
                conn.execute(f"DROP INDEX IF EXISTS {index}")
            conn.executescript(_SCHEMA_SQL)
            for row in rows:
                status = FactStatus(row["status"]).value
                updated = _aware(row["updated_at"]) or utc_now()
                conn.execute(
                    "INSERT INTO facts (key, value, category, status, confidence, source, scope, scope_ref, "
                    "valid_from, valid_to, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'global', '', ?, ?, ?, ?)",
                    (
                        row["key"],
                        row["value"],
                        normalize_category(row["category"]),
                        status,
                        float(row["confidence"]),
                        FactSource.USER.value if row["source"] == "user" else FactSource.IMPORT.value,
                        _aware(row["created_at"]) or updated,
                        updated if status == FactStatus.DEPRECATED.value else None,
                        _aware(row["created_at"]) or updated,
                        updated,
                    ),
                )
            conn.execute("DROP TABLE facts_v1")
        logger.info("FactsStore: %d fato(s) migrados para o esquema v2 (backup em %s).", len(rows), backup)

    # ── Escrita ──

    def upsert(self, fact: FactEntry) -> FactEntry:
        """Grava respeitando o anti-poisoning; valor novo SUPERA a versão anterior (nada é apagado).

        Raises:
            FactPoisoningAttempt: PROVISIONAL sobre CONFIRMED vigente ou sobre DEPRECATED.
        """
        with self._lock:
            conn = self._db()
            scope_ref = fact.scope_ref or ""
            head = self._head(fact.key, fact.scope.value, scope_ref)
            protected = (FactStatus.CONFIRMED, FactStatus.DEPRECATED)
            if head is not None and fact.status == FactStatus.PROVISIONAL and head.status in protected:
                logger.warning("FactPoisoningAttempt bloqueado: '%s' é %s.", fact.key, head.status.value)
                raise FactPoisoningAttempt(fact.key, head.status)
            now = utc_now()
            if head is not None and head.status != FactStatus.DEPRECATED and head.value == fact.value:
                status = FactStatus.CONFIRMED if FactStatus.CONFIRMED in (fact.status, head.status) else head.status
                with conn:
                    conn.execute(
                        "UPDATE facts SET category = ?, status = ?, confidence = ?, trigger = COALESCE(?, trigger), "
                        "source = CASE WHEN ? = 'user' THEN 'user' ELSE source END, updated_at = ? WHERE id = ?",
                        (
                            normalize_category(fact.category),
                            status.value,
                            max(fact.confidence, head.confidence),
                            fact.trigger,
                            fact.source,
                            now,
                            head.id,
                        ),
                    )
                updated = self.get_by_id(int(head.id or 0))
                assert updated is not None
                return updated
            valid_from = fact.valid_from.astimezone(UTC).isoformat() if fact.valid_from else now
            with conn:
                if head is not None:
                    # Tira a cabeça do índice único antes de inserir a sucessora.
                    conn.execute(
                        "UPDATE facts SET superseded_by = -1, valid_to = COALESCE(valid_to, ?), updated_at = ? WHERE id = ?",
                        (valid_from, now, head.id),
                    )
                cursor = conn.execute(
                    "INSERT INTO facts (key, value, category, status, confidence, source, scope, scope_ref, "
                    "evidence_count, session_id, trigger, valid_from, supersedes, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?)",
                    (
                        fact.key,
                        fact.value,
                        normalize_category(fact.category),
                        fact.status.value,
                        fact.confidence,
                        fact.source,
                        fact.scope.value,
                        scope_ref,
                        fact.session_id,
                        fact.trigger,
                        valid_from,
                        head.id if head is not None else None,
                        now,
                        now,
                    ),
                )
                new_id = int(cursor.lastrowid or 0)
                if head is not None:
                    conn.execute("UPDATE facts SET superseded_by = ? WHERE id = ?", (new_id, head.id))
            saved = self.get_by_id(new_id)
            assert saved is not None
            return saved

    def confirm(self, fact_id: int) -> bool:
        """PROVISIONAL -> CONFIRMED (pedido do Senhor ou evidência suficiente)."""
        with self._lock:
            conn = self._db()
            with conn:
                cursor = conn.execute(
                    "UPDATE facts SET status = 'CONFIRMED', updated_at = ? WHERE id = ? AND status = 'PROVISIONAL' "
                    "AND superseded_by IS NULL",
                    (utc_now(), fact_id),
                )
            return cursor.rowcount > 0

    def deprecate(self, key: str, *, source: str | None = None, scope: str | None = None) -> bool:
        """DEPRECATED (com ``valid_to``) em todas as cabeças da chave; inferência não a traz de volta."""
        with self._lock:
            conn = self._db()
            now = utc_now()
            sql = (
                "UPDATE facts SET status = 'DEPRECATED', valid_to = COALESCE(valid_to, ?), updated_at = ?, "
                "source = COALESCE(?, source) WHERE key = ? AND superseded_by IS NULL"
            )
            params: list[Any] = [now, now, source, key]
            if scope is not None:
                sql += " AND scope = ?"
                params.append(scope)
            with conn:
                cursor = conn.execute(sql, params)
            found = cursor.rowcount > 0
            if not found:
                logger.warning("deprecate(): chave '%s' não encontrada.", key)
            return found

    def deprecate_id(self, fact_id: int, *, source: str | None = None) -> bool:
        """``desfazer`` de uma linha "aprendi": DEPRECATED com ``source=user``."""
        with self._lock:
            conn = self._db()
            now = utc_now()
            with conn:
                cursor = conn.execute(
                    "UPDATE facts SET status = 'DEPRECATED', valid_to = COALESCE(valid_to, ?), updated_at = ?, "
                    "source = COALESCE(?, source) WHERE id = ? AND superseded_by IS NULL",
                    (now, now, source, fact_id),
                )
            return cursor.rowcount > 0

    # ── Evidência ──

    def add_evidence(self, fact_id: int, session_id: str, ref_kind: EvidenceKind, ref_id: str) -> bool:
        """Liga uma prova ao fato (idempotente); devolve False se ela já estava lá."""
        if ref_kind not in EVIDENCE_KINDS:
            raise ValueError(f"tipo de evidência inválido: {ref_kind}")
        with self._lock:
            conn = self._db()
            with conn:
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO fact_evidence (fact_id, session_id, ref_kind, ref_id, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (fact_id, session_id, ref_kind, ref_id, utc_now()),
                )
                conn.execute(
                    "UPDATE facts SET evidence_count = (SELECT COUNT(*) FROM fact_evidence WHERE fact_id = ?) WHERE id = ?",
                    (fact_id, fact_id),
                )
            return cursor.rowcount > 0

    def evidence(self, fact_id: int) -> list[dict[str, str]]:
        rows = self._db().execute(
            "SELECT session_id, ref_kind, ref_id, created_at FROM fact_evidence WHERE fact_id = ? ORDER BY id",
            (fact_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def user_sessions(self, fact_id: int) -> int:
        """Sessões distintas em que o Senhor sustentou o fato (falas, não declarações do modelo)."""
        row = self._db().execute(
            "SELECT COUNT(DISTINCT session_id) FROM fact_evidence WHERE fact_id = ? AND ref_kind = 'user_msg'",
            (fact_id,),
        ).fetchone()
        return int(row[0])

    def promote_if_earned(self, fact_id: int, threshold: int = PROMOTION_SESSIONS) -> bool:
        """PROVISIONAL vira CONFIRMED com falas do Senhor em ``threshold`` sessões distintas."""
        fact = self.get_by_id(fact_id)
        if fact is None or fact.status != FactStatus.PROVISIONAL:
            return False
        if self.user_sessions(fact_id) < threshold:
            return False
        return self.confirm(fact_id)

    # ── Leitura ──

    def _head(self, key: str, scope: str, scope_ref: str) -> FactEntry | None:
        row = self._db().execute(
            "SELECT * FROM facts WHERE key = ? AND scope = ? AND scope_ref = ? AND superseded_by IS NULL",
            (key, scope, scope_ref),
        ).fetchone()
        return self._row_to_entry(row) if row else None

    def get(self, key: str, *, scope: str | None = None, scope_ref: str | None = None) -> FactEntry | None:
        """Versão atual da chave (a global primeiro, depois a mais recente)."""
        sql = "SELECT * FROM facts WHERE key = ? AND superseded_by IS NULL"
        params: list[Any] = [key]
        if scope is not None:
            sql += " AND scope = ?"
            params.append(scope)
        if scope_ref is not None:
            sql += " AND scope_ref = ?"
            params.append(scope_ref)
        sql += " ORDER BY (scope = 'global') DESC, id DESC LIMIT 1"
        row = self._db().execute(sql, params).fetchone()
        return self._row_to_entry(row) if row else None

    def get_by_id(self, fact_id: int) -> FactEntry | None:
        row = self._db().execute("SELECT * FROM facts WHERE id = ?", (fact_id,)).fetchone()
        return self._row_to_entry(row) if row else None

    def history(self, key: str) -> list[FactEntry]:
        """Linhagem completa da chave, da mais antiga à atual."""
        rows = self._db().execute("SELECT * FROM facts WHERE key = ? ORDER BY id", (key,)).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def search(
        self,
        category: str | None = None,
        status: FactStatus | None = None,
        limit: int = 50,
        *,
        scope: str | None = None,
        scope_ref: str | None = None,
    ) -> list[FactEntry]:
        """Cabeças das linhagens (o estado atual de cada fato), com filtros opcionais."""
        clauses = ["superseded_by IS NULL"]
        params: list[Any] = []
        if category is not None:
            clauses.append("category = ?")
            params.append(normalize_category(category))
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if scope is not None:
            clauses.append("scope = ?")
            params.append(scope)
        if scope_ref is not None:
            clauses.append("scope_ref = ?")
            params.append(scope_ref)
        params.append(limit)
        rows = self._db().execute(
            f"SELECT * FROM facts WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC, id DESC LIMIT ?",
            params,
        ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def corrections(self, since: str, limit: int = 50) -> list[FactEntry]:
        """Fatos que o Senhor desfez desde *since* (ISO): DEPRECATED, ``source=user``, sem sucessor.

        Viram a seção "Correções" do core (RR-06): o que foi desfeito precisa ser dito ao modelo,
        senão o transcript e o recall puxam o valor antigo de volta.
        """
        rows = self._db().execute(
            "SELECT * FROM facts WHERE status = 'DEPRECATED' AND source = 'user' AND superseded_by IS NULL "
            "AND updated_at >= ? ORDER BY updated_at DESC, id DESC LIMIT ?",
            (since, limit),
        ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def search_text(
        self,
        query: str,
        limit: int = 20,
        *,
        include_provisional: bool = True,
        scope_refs: tuple[str, ...] | None = None,
    ) -> list[FactEntry]:
        """Fatos vigentes que casam com *query* no FTS5 (``key + value``), por relevância."""
        expression = fts_match(query)
        if not expression:
            return []
        statuses = ("CONFIRMED", "PROVISIONAL") if include_provisional else ("CONFIRMED",)
        sql = (
            "SELECT f.* FROM facts_fts JOIN facts f ON f.id = facts_fts.rowid "
            "WHERE facts_fts MATCH ? AND f.superseded_by IS NULL AND f.status IN (?, ?)"
        )
        params: list[Any] = [expression, statuses[0], statuses[-1]]
        if scope_refs is not None:
            marks = ", ".join("?" for _ in scope_refs) or "''"
            sql += f" AND (f.scope IN ('global', 'device') OR f.scope_ref IN ({marks}))"
            params.extend(scope_refs)
        sql += " ORDER BY bm25(facts_fts), f.status = 'CONFIRMED' DESC, f.updated_at DESC LIMIT ?"
        params.append(limit)
        try:
            rows = self._db().execute(sql, params).fetchall()
        except sqlite3.OperationalError as exc:  # expressão FTS inválida: nunca derruba o recall
            logger.debug("FactsStore: busca FTS falhou (%s).", exc)
            return []
        return [self._row_to_entry(r) for r in rows]

    def current(
        self,
        *,
        status: FactStatus | None = FactStatus.CONFIRMED,
        scope: str | None = None,
        scope_ref: str | None = None,
        category: str | None = None,
        limit: int = 500,
    ) -> list[FactEntry]:
        """Fatos vigentes (não DEPRECATED, não superados)."""
        facts = self.search(category=category, status=status, limit=limit, scope=scope, scope_ref=scope_ref)
        return [f for f in facts if f.status != FactStatus.DEPRECATED]

    def count(self) -> int:
        return int(self._db().execute("SELECT COUNT(*) FROM facts WHERE superseded_by IS NULL").fetchone()[0])

    def count_confirmed(self) -> int:
        return int(
            self._db()
            .execute("SELECT COUNT(*) FROM facts WHERE status = 'CONFIRMED' AND superseded_by IS NULL")
            .fetchone()[0]
        )

    def meta(self, key: str) -> str | None:
        row = self._db().execute("SELECT value FROM facts_meta WHERE key = ?", (key,)).fetchone()
        return str(row[0]) if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            conn = self._db()
            with conn:
                conn.execute("INSERT OR REPLACE INTO facts_meta(key, value) VALUES (?, ?)", (key, value))

    # ── Conversão ──

    def _ensure_open(self) -> None:
        self._db()

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> FactEntry:
        return FactEntry(
            id=row["id"],
            key=row["key"],
            value=row["value"],
            category=row["category"],
            status=FactStatus(row["status"]),
            confidence=row["confidence"],
            source=row["source"],
            scope=FactScope(row["scope"]),
            scope_ref=row["scope_ref"] or None,
            evidence_count=row["evidence_count"],
            session_id=row["session_id"],
            trigger=row["trigger"],
            valid_from=_parse(row["valid_from"]),
            valid_to=_parse(row["valid_to"]),
            supersedes=row["supersedes"],
            superseded_by=row["superseded_by"],
            created_at=_parse(row["created_at"]) or datetime.now(UTC),
            updated_at=_parse(row["updated_at"]) or datetime.now(UTC),
        )
