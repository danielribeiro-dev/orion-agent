"""
O.R.I.O.N — Navegação entre daily e threads (v0.5.3 Sprint 3, ADR-051)

Decide para onde a conversa vai, sem tocar na sessão viva: a ``AgentSession`` aplica o
``SessionSwitch`` devolvido (id, histórico, semente a gravar, mensagens a acrescentar).

- Daily: ``daily_switch`` anexa à daily do dia; a semente é o resumo curto da anterior.
- Thread: registrada no índice no primeiro pedido, com evento-link na daily.
- ``branch``: thread filha com contexto mínimo (últimos 2 turnos + resumo).
- ``find``: sessão por id, título ou data (``session_switch``, ``/resume <filtro>``).
- ``merge``: fecha a thread filha com checkpoint e volta ao pai só com ele (substitui o
  ``BranchManager`` em RAM da v0.2.0).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from orion.gateway.models import LLMMessage, MessageRole
from orion.sessions import index as index_module
from orion.sessions.clock import day_of_daily
from orion.sessions.daily import DailyBook, daily_title
from orion.sessions.index import SessionIndex, SessionKind, SessionRecord, provisional_title
from orion.sessions.query import SessionQuery, parse_query
from orion.sessions.store import JsonlSessionStore, SessionNotFoundError
from orion.sessions.transcript import TranscriptEntry, replay, user_turns
from orion.timeline.autocompact import turn_starts
from orion.timeline.checkpoint_synthesis import synthesize_checkpoint

#: Pedidos anteriores citados no resumo da semente de uma thread.
_SEED_PREVIEWS = 8
#: Semente "Contexto da daily" de uma thread nova (RR-08): até 300 tokens, sem LLM.
DAILY_SEED_TOKENS = 300
_CONTEXT_MARK = "(contexto, não é um pedido)"


def _first_line(text: str, limit: int = 140) -> str:
    for line in text.splitlines():
        line = " ".join(line.split())
        if line:
            return line[:limit]
    return ""


def daily_turn_digest(history: list[LLMMessage]) -> list[tuple[str, str]]:
    """(pedido, primeira linha da resposta) de cada turno do Senhor, do mais recente ao mais antigo."""
    starts = turn_starts(history)
    pairs: list[tuple[str, str]] = []
    for n, start in enumerate(starts):
        asked = " ".join(history[start].text.split())
        if not asked or _CONTEXT_MARK in asked:
            continue
        end = starts[n + 1] if n + 1 < len(starts) else len(history)
        answer = ""
        for message in history[start + 1 : end]:
            if message.role == MessageRole.ASSISTANT and message.text.strip():
                answer = message.text
        pairs.append((asked[:160], _first_line(answer)))
    return list(reversed(pairs))


@dataclass
class SessionSwitch:
    """Troca de sessão a aplicar na ``AgentSession``."""

    session_id: str
    kind: SessionKind
    daily_id: str | None
    parent_id: str | None
    history: list[LLMMessage]
    notice: str
    seed: list[LLMMessage] | None = None  # gravada como ``compact`` no transcript novo
    append: list[LLMMessage] = field(default_factory=list)  # gravadas como mensagens depois
    follow_today: bool = False  # a daily acompanha a virada do dia


def _pair(text: str) -> list[LLMMessage]:
    return [
        LLMMessage(role=MessageRole.USER, content=text),
        LLMMessage(role=MessageRole.ASSISTANT, content="Entendido."),
    ]


class SessionNavigator:
    """Índice + store + daily: o mapa das sessões do Senhor."""

    def __init__(self, index: SessionIndex, store: JsonlSessionStore, workspace: Path, user_home: Path) -> None:
        self.index = index
        self.store = store
        self.dailies = DailyBook(index, store)
        self.workspace = workspace.resolve()
        self.user_home = user_home.resolve()

    @property
    def in_home(self) -> bool:
        return self.workspace == self.user_home

    @property
    def workspace_label(self) -> str | None:
        """Workspace gravado nas threads (None em ``~``: a vida, não um projeto)."""
        return None if self.in_home else str(self.workspace)

    def _history(self, session_id: str) -> tuple[list[LLMMessage], int]:
        try:
            entries = self.store.load(session_id)
        except SessionNotFoundError:
            return [], 0
        return replay(entries), len(user_turns(entries))

    # ── Daily ──

    def daily_switch(self) -> SessionSwitch:
        state = self.dailies.ensure()
        today = state.today
        history, turns = self._history(today.id)
        seed: list[LLMMessage] | None = None
        if not history and today.opening:
            seed = _pair(f"Resumo da daily anterior (contexto, não é um pedido):\n{today.opening}")
            history = list(seed)
        if turns:
            notice = f"{daily_title(today.id)}: {turns} pedido(s)."
        elif seed:
            notice = f"{daily_title(today.id)} aberta com o resumo da anterior."
        else:
            notice = f"{daily_title(today.id)} aberta."
        return SessionSwitch(
            session_id=today.id,
            kind="daily",
            daily_id=today.id,
            parent_id=None,
            history=history,
            notice=notice,
            seed=seed,
            follow_today=True,
        )

    def workspace_switch(self, *, resume_hours: float, new: bool = False) -> SessionSwitch | None:
        """TUI aberta num repo (RR-08): retoma a thread recente do workspace ou nasce com contexto.

        * Retoma a thread mais recente deste workspace se ela é da daily de hoje, está aberta e teve
          atividade nas últimas *resume_hours* horas (``0`` ou *new* desligam a retomada).
        * Senão, thread nova com a semente "Contexto da daily": abertura e últimos turnos da daily
          (pedido + 1 linha de resposta), até 300 tokens, sem LLM. Sem nada na daily: ``None``.
        """
        if self.in_home:
            return None
        today = self.index.get(self.dailies.today_id())
        if today is None:
            return None  # sem daily hoje: nada a retomar nem a resumir (e nada é criado aqui)
        name = self.workspace.name or str(self.workspace)
        if not new and resume_hours > 0:
            threads = self.index.search(SessionQuery(kind="thread", workspace=self.workspace_label), limit=5)
            limit = datetime.fromisoformat(index_module._now()) - timedelta(hours=resume_hours)
            for record in threads:
                if record.daily_id != today.id or record.closed_at:
                    continue
                try:
                    updated = datetime.fromisoformat(record.updated_at)
                except ValueError:
                    continue
                if (updated if updated.tzinfo else updated.replace(tzinfo=UTC)) < limit:
                    continue
                history, turns = self._history(record.id)
                return SessionSwitch(
                    session_id=record.id,
                    kind="thread",
                    daily_id=today.id,
                    parent_id=record.parent_id,
                    history=history,
                    notice=f"thread de {name} retomada · {turns} pedido(s) · /resume daily volta",
                )
        daily_history, _ = self._history(today.id)
        digest = daily_turn_digest(daily_history)
        opening = " ".join((today.opening or "").split())
        if not digest and not opening:
            return None
        title = daily_title(today.id)
        lines = [f"Contexto da {title} (contexto, não é um pedido). Esta é uma thread em {self.workspace}."]
        budget = DAILY_SEED_TOKENS * 4 - len(lines[0])
        if digest:
            lines.append("Últimos pedidos na daily (do mais recente):")
            for asked, answer in digest:
                line = f"- {asked}" + (f" → {answer}" if answer else "")
                if len(line) > budget:
                    break
                lines.append(line)
                budget -= len(line)
        if opening and len(opening) + 20 <= budget:
            lines.append(f"Abertura da daily: {opening[: budget - 20]}")
        seed = _pair("\n".join(lines))
        day = day_of_daily(today.id)
        label = f"daily {day:%d/%m}" if day is not None else "daily"
        return SessionSwitch(
            session_id=str(uuid.uuid4()),
            kind="thread",
            daily_id=today.id,
            parent_id=None,
            history=list(seed),
            notice=f"thread de {name} · {label} · /resume daily volta",
            seed=seed,
        )

    def named_thread(self, title: str) -> SessionSwitch:
        """Thread fixa da daily de hoje com *title* (ex.: "telegram", ADR-057): retoma ou cria."""
        today = self.dailies.ensure().today
        for record in self.index.children(today.id):
            if record.kind == "thread" and record.title == title and not record.closed_at and not record.workspace:
                history, turns = self._history(record.id)
                return SessionSwitch(
                    session_id=record.id,
                    kind="thread",
                    daily_id=today.id,
                    parent_id=record.parent_id,
                    history=history,
                    notice=f"thread '{title}' retomada · {turns} pedido(s)",
                )
        record = self.index.register(
            str(uuid.uuid4()), "thread", title=title, title_source="user", daily_id=today.id, parent_id=today.id
        )
        self._link(today.id, record, title)
        return SessionSwitch(
            session_id=record.id,
            kind="thread",
            daily_id=today.id,
            parent_id=today.id,
            history=[],
            notice=f"thread '{title}' aberta",
        )

    # ── Registro por turno ──

    def ensure_registered(
        self, session_id: str, *, kind: SessionKind, daily_id: str, parent_id: str | None, first_text: str
    ) -> SessionRecord:
        """Thread nasce no índice no primeiro pedido e ganha um evento-link na daily."""
        existing = self.index.get(session_id)
        if existing is not None:
            return existing
        record = self.index.register(
            session_id,
            kind,
            daily_id=daily_id,
            parent_id=parent_id,
            workspace=self.workspace_label if kind == "thread" else None,
        )
        if kind == "thread":
            self._link(daily_id, record, provisional_title(first_text))
        return record

    def _link(self, daily_id: str, record: SessionRecord, title: str) -> None:
        self.store.append_event(
            daily_id,
            TranscriptEntry.of_meta(
                event="thread_opened",
                thread_id=record.id,
                title=title,
                workspace=record.workspace or "",
                parent_id=record.parent_id or "",
            ),
        )

    # ── Thread a partir da conversa (session_branch, /branch) ──

    def branch(
        self, title: str, reason: str, *, origin_id: str, history: list[LLMMessage]
    ) -> SessionSwitch:
        title = provisional_title(title) or "Thread"
        today = self.dailies.ensure().today
        origin = self.index.get(origin_id)
        starts = turn_starts(history)
        cut = starts[-2] if len(starts) >= 2 else (starts[0] if starts else len(history))
        earlier, tail = history[:cut], history[cut:]
        previews = [
            " ".join(earlier[i].text.split())[:80] for i in turn_starts(earlier) if earlier[i].text.strip()
        ][-_SEED_PREVIEWS:]
        origin_name = origin.display_title if origin else origin_id[:8]
        lines = [f"Thread '{title}' aberta a partir de '{origin_name}'."]
        if reason:
            lines.append(f"Motivo: {reason}")
        if previews:
            lines.append("Antes disso, na conversa de origem: " + "; ".join(previews))
        seed = _pair("\n".join(lines)) + list(tail)
        thread_id = str(uuid.uuid4())
        record = self.index.register(
            thread_id,
            "thread",
            title=title,
            daily_id=today.id,
            parent_id=origin_id,
            workspace=self.workspace_label,
            turn_count=len(turn_starts(tail)),
        )
        self._link(today.id, record, title)
        return SessionSwitch(
            session_id=thread_id,
            kind="thread",
            daily_id=today.id,
            parent_id=origin_id,
            history=list(seed),
            notice=f"Thread '{title}' aberta ({thread_id[:8]}).",
            seed=seed,
        )

    # ── Achar e voltar ──

    def candidates(self, text: str, *, exclude: str | None = None, limit: int = 5) -> list[SessionRecord]:
        """Sessões que casam com id/prefixo ou com o filtro (nome e data)."""
        token = text.strip()
        if token and " " not in token:
            ids = self.index.resolve(token)
            if len(ids) == 1:
                record = self.index.get(ids[0])
                if record is not None and record.id != exclude:
                    return [record]
        query = self.parse(token)
        found = [r for r in self.index.search(query, limit=limit + 1) if r.id != exclude]
        return found[:limit]

    def parse(self, text: str) -> SessionQuery:
        today = day_of_daily(self.dailies.today_id())
        assert today is not None
        return parse_query(text, today, self.workspace)

    def switch_to(self, record: SessionRecord) -> SessionSwitch:
        history, turns = self._history(record.id)
        today_id = self.dailies.today_id()
        return SessionSwitch(
            session_id=record.id,
            kind=record.kind,
            daily_id=record.daily_id,
            parent_id=record.parent_id,
            history=history,
            notice=f"Sessão '{record.display_title}' retomada: {turns} pedido(s).",
            follow_today=record.id == today_id,
        )

    def find(self, text: str, *, current: str) -> tuple[SessionSwitch, list[SessionRecord]]:
        """Melhor sessão para ``text`` (a mais recente que casa) e as demais candidatas."""
        found = self.candidates(text, exclude=current)
        if not found:
            raise LookupError(f"nenhuma sessão casa com '{text}'.")
        return self.switch_to(found[0]), found[1:]

    # ── /merge ──

    def merge(self, current: str, outcome: str) -> tuple[str, SessionSwitch]:
        record = self.index.get(current)
        if record is None or not record.parent_id:
            raise ValueError("Não há o que mesclar: esta sessão não é uma thread aberta por /branch.")
        try:
            entries = self.store.load(current)
        except SessionNotFoundError:
            entries = []
        actions = [t.preview for t in user_turns(entries)]
        files = sorted({e.file.path for e in entries if e.kind == "file_change" and e.file is not None})
        checkpoint = synthesize_checkpoint(
            branch_name=record.display_title, actions_summary=actions[:10], modified_files=files, outcome=outcome
        )
        self.index.close_session(current, card={"checkpoint": checkpoint, "actions": actions[:10], "files": files})
        parent = self.index.get(record.parent_id)
        history, _turns = self._history(record.parent_id)
        extra = _pair(f"Checkpoint da thread '{record.display_title}':\n{checkpoint}")
        switch = SessionSwitch(
            session_id=record.parent_id,
            kind=parent.kind if parent else "thread",
            daily_id=parent.daily_id if parent else record.daily_id,
            parent_id=parent.parent_id if parent else None,
            history=history + extra,
            notice=f"De volta a '{parent.display_title if parent else record.parent_id[:8]}'.",
            append=extra,
            follow_today=bool(parent and parent.kind == "daily" and parent.id == self.dailies.today_id()),
        )
        return checkpoint, switch
