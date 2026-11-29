"""
O.R.I.O.N — Sinais implícitos (v0.5.3 Sprint 4, ADR-050 §10)

Aprender com o que o Senhor FAZ, não só com o que ele diz. Determinístico, local, zero token,
só com eventos que o ORION já produz:

* PEP: aprovado, negado, "sempre" (assinatura do comando ou caminho);
* ``/undo`` e o "desfazer" de uma linha "aprendi";
* edição do Senhor sobre uma escrita do agente (hash no fim do turno, comparado no turno
  seguinte e no fechamento; diff resumido em até 20 linhas);
* interrupção (Esc) seguida de reformulação; resposta reescrita a pedido ("mais curto",
  "sem tabela");
* horário e duração da atividade por dia (só agregados).

Sinais entram RESUMIDOS no delta do Mordomo (``signal:<id>``): reforçam, nunca bastam sozinhos
para um fato. Nunca saem da máquina além desse resumo.
"""

from __future__ import annotations

import difflib
import hashlib
import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from orion.memory.salience import _fold

SIGNAL_KINDS = frozenset(
    {
        "pep_approved", "pep_denied", "pep_always", "undo", "learned_undo",
        "user_edit", "interrupt", "rewrite",
    }
)
MAX_DIFF_LINES = 20
MAX_TRACKED_BYTES = 256_000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL,
    subject    TEXT NOT NULL,
    detail     TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL DEFAULT '',
    ts         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_signals_session ON signals(session_id, id);
CREATE TABLE IF NOT EXISTS activity_days (
    day      TEXT PRIMARY KEY,
    first_at TEXT NOT NULL,
    last_at  TEXT NOT NULL,
    turns    INTEGER NOT NULL DEFAULT 0,
    active_s REAL NOT NULL DEFAULT 0
);
"""

_REWRITE = re.compile(
    r"\b(mais curt[oa]|mais resumid[oa]|resum(e|a|ir)|encurt\w*|sem tabela|sem tabelas|sem emoji|"
    r"menos verbos\w*|mais direto|em topicos|em lista|reescrev\w*|refaz\w*|de novo,? mas|"
    r"shorter|no tables?)\b"
)
_IDLE_GAP_S = 30 * 60  # pausa maior que isso não conta como atividade contínua


@dataclass(frozen=True)
class Signal:
    id: int
    kind: str
    subject: str
    detail: str
    session_id: str
    ts: str

    @property
    def ref(self) -> str:
        return f"signal:{self.id}"

    def render(self) -> str:
        head = f"[{self.ref}] {self.kind}: {self.subject}"
        return f"{head}\n  {self.detail}" if self.detail else head


def is_rewrite_request(text: str) -> bool:
    return bool(_REWRITE.search(_fold(text)))


class SignalStore:
    """Tabela ``signals`` e agregados de atividade (no ``facts.db``, mesma máquina, 0600)."""

    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        self._lock = threading.RLock()

    def close(self) -> None:
        self._conn.close()

    def record(self, kind: str, subject: str, detail: str = "", session_id: str = "") -> int:
        if kind not in SIGNAL_KINDS:
            raise ValueError(f"sinal desconhecido: {kind}")
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "INSERT INTO signals (kind, subject, detail, session_id, ts) VALUES (?, ?, ?, ?, ?)",
                (kind, subject[:300], detail[:2000], session_id, datetime.now(UTC).isoformat()),
            )
        return int(cursor.lastrowid or 0)

    def since(self, last_id: int, *, session_id: str | None = None, limit: int = 50) -> list[Signal]:
        sql = "SELECT * FROM signals WHERE id > ?"
        params: list[object] = [last_id]
        if session_id is not None:
            sql += " AND session_id = ?"
            params.append(session_id)
        sql += " ORDER BY id LIMIT ?"
        params.append(limit)
        return [Signal(**dict(r)) for r in self._conn.execute(sql, params)]

    def get(self, signal_id: int) -> Signal | None:
        row = self._conn.execute("SELECT * FROM signals WHERE id = ?", (signal_id,)).fetchone()
        return Signal(**dict(row)) if row else None

    def last_id(self) -> int:
        row = self._conn.execute("SELECT COALESCE(MAX(id), 0) FROM signals").fetchone()
        return int(row[0])

    # ── Ritmo (só agregados) ──

    def touch_activity(self, at: datetime | None = None) -> None:
        """Um pedido do Senhor: atualiza o primeiro/último horário e o tempo ativo do dia."""
        moment = (at or datetime.now(UTC)).astimezone()
        day = moment.date().isoformat()
        iso = moment.isoformat()
        with self._lock, self._conn:
            row = self._conn.execute("SELECT last_at FROM activity_days WHERE day = ?", (day,)).fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO activity_days (day, first_at, last_at, turns, active_s) VALUES (?, ?, ?, 1, 0)",
                    (day, iso, iso),
                )
                return
            gap = (moment - datetime.fromisoformat(row["last_at"])).total_seconds()
            active = gap if 0 < gap <= _IDLE_GAP_S else 0.0
            self._conn.execute(
                "UPDATE activity_days SET last_at = ?, turns = turns + 1, active_s = active_s + ? WHERE day = ?",
                (iso, active, day),
            )

    def activity(self, day: str) -> dict[str, object] | None:
        row = self._conn.execute("SELECT * FROM activity_days WHERE day = ?", (day,)).fetchone()
        return dict(row) if row else None


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def diff_summary(before: str, after: str, path: str, limit: int = MAX_DIFF_LINES) -> str:
    """Até *limit* linhas de diff (+/-) do que o Senhor mudou."""
    lines = [
        line.rstrip("\n")
        for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ]
    clipped = [line[:160] for line in lines[:limit]]
    if len(lines) > limit:
        clipped.append(f"... +{len(lines) - limit} linhas")
    return f"{path}\n" + "\n".join(clipped)


class EditWatcher:
    """Edição do Senhor sobre o que o agente escreveu: hash no fim do turno, comparado depois."""

    def __init__(self) -> None:
        self._written: dict[Path, tuple[str, str]] = {}  # caminho -> (sha, texto escrito pelo agente)

    def agent_wrote(self, path: Path, text: str) -> None:
        if len(text.encode("utf-8", "replace")) <= MAX_TRACKED_BYTES:
            self._written[path] = (_sha(text), text)

    def check(self) -> list[tuple[Path, str]]:
        """Arquivos que mudaram sem o ORION: (caminho, diff resumido). Esquece os verificados."""
        found: list[tuple[Path, str]] = []
        for path, (sha, text) in list(self._written.items()):
            try:
                current = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                self._written.pop(path, None)
                continue
            if _sha(current) != sha:
                found.append((path, diff_summary(text, current, str(path))))
                self._written.pop(path, None)
        return found
