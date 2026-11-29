"""
O.R.I.O.N — Transcript de sessão (v0.5.0 Sprint 3, CA-04)

A sessão é um log JSONL append-only de ``TranscriptEntry``. O estado da conversa é
reconstruído por ``replay``: ``message`` acrescenta; ``compact`` SUBSTITUI a conversa por
um instantâneo (a auto-compactação); ``file_change`` não afeta a conversa — registra uma
mutação de arquivo (com ponteiros para blobs) para o ``/rewind`` desfazê-la.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from orion.gateway.models import LLMMessage, MessageRole
from orion.timeline.autocompact import is_turn_start

EntryKind = Literal["meta", "message", "compact", "file_change"]


def _now() -> str:
    return datetime.now(UTC).isoformat()


class FileSnapshot(BaseModel):
    """Uma mutação de arquivo; ``before_sha`` None = arquivo criado. Conteúdo vive em blobs."""

    path: str
    before_sha: str | None = None
    after_sha: str
    agent_id: str | None = None  # subagent que mutou o arquivo (None = agente principal)


class TranscriptEntry(BaseModel):
    """Linha do transcript. ``index`` é atribuído pelo store (posição no arquivo)."""

    index: int = -1
    ts: str = Field(default_factory=_now)
    kind: EntryKind
    message: LLMMessage | None = None
    messages: list[LLMMessage] | None = None
    file: FileSnapshot | None = None
    meta: dict[str, Any] | None = None

    @classmethod
    def of_message(cls, message: LLMMessage) -> TranscriptEntry:
        return cls(kind="message", message=message)

    @classmethod
    def of_compact(cls, messages: list[LLMMessage]) -> TranscriptEntry:
        return cls(kind="compact", messages=list(messages))

    @classmethod
    def of_file(cls, snapshot: FileSnapshot) -> TranscriptEntry:
        return cls(kind="file_change", file=snapshot)

    @classmethod
    def of_meta(cls, **meta: Any) -> TranscriptEntry:
        return cls(kind="meta", meta=meta)


class SessionMeta(BaseModel):
    """Resumo de uma sessão para listagem (``/resume``, ``--continue``)."""

    session_id: str
    workspace: str
    created_at: str
    updated_at: str
    turns: int
    preview: str = ""
    title: str = ""
    kind: str = "thread"


class TurnRef(BaseModel):
    """Um turno do usuário endereçável pelo ``/rewind``."""

    number: int
    entry_index: int
    preview: str


def replay(entries: list[TranscriptEntry]) -> list[LLMMessage]:
    """Reconstrói a conversa a partir do log."""
    messages: list[LLMMessage] = []
    for entry in entries:
        if entry.kind == "message" and entry.message is not None:
            messages.append(entry.message)
        elif entry.kind == "compact" and entry.messages is not None:
            messages = list(entry.messages)
    return messages


def user_turns(entries: list[TranscriptEntry]) -> list[TurnRef]:
    """Pedidos do usuário (numerados a partir de 1) que podem servir de ponto de retorno."""
    turns: list[TurnRef] = []
    for entry in entries:
        message = entry.message
        if entry.kind == "message" and message is not None and is_turn_start(message):
            text = "".join(b.text or "" for b in message.blocks if b.type == "text")
            first = " ".join(text.split())[:80]
            turns.append(TurnRef(number=len(turns) + 1, entry_index=entry.index, preview=first))
    return turns


def file_changes_from(entries: list[TranscriptEntry], start_index: int) -> list[FileSnapshot]:
    """Mutações de arquivo registradas a partir de ``start_index``, da mais recente à mais antiga."""
    changes = [
        e.file for e in entries if e.kind == "file_change" and e.file is not None and e.index >= start_index
    ]
    return list(reversed(changes))


# ── Exibição do histórico (v0.5.3 Sprint 4, CA-26) ───────────────────────────
#
# A tela é montada das entradas CRUAS, não do ``replay``: depois de uma compactação o modelo vê
# o resumo, mas os turnos antigos continuam visíveis, com uma marca no ponto do corte. Nada aqui
# faz I/O nem chama o modelo; os diffs saem dos blobs pelo lado da TUI.

HistoryKind = Literal["user", "thinking", "text", "tool", "line", "compacted", "inherited", "thread", "note"]

#: Mensagem que o engine envia quando a resposta bateu em ``max_tokens`` (não é pedido do Senhor).
CONTINUE_TEXT = "Continue exatamente de onde parou."
#: Blocos que o ORION anexa ao pedido (menções, recursos MCP, recall antigo): fora da tela.
_ATTACHMENT_MARKERS = (
    "\n\n<recalled_context>",
    "\n\n<background_events>",
    "\n\n<file path=",
    "\n\n<mcp_resource ",
)
#: Evento ``meta`` com uma linha de interface gravada durante o turno (aviso, PEP, rodapé).
DISPLAY_KEY = "display"
DISPLAY_METHODS = frozenset({"warn", "error", "agent_line", "decision", "turn_summary", "learned", "forgot"})


@dataclass
class HistoryEvent:
    """Um elemento da tela: pedido, raciocínio, texto, ferramenta, linha, marca."""

    kind: HistoryKind
    data: dict[str, Any] = field(default_factory=dict)

    def estimate(self, width: int) -> int:
        """Altura aproximada em linhas (a tela cheia só monta o que entra na janela)."""
        width = max(width, 20)

        def rows(text: str) -> int:
            return sum(1 + len(line) // width for line in text.splitlines()) or 1

        if self.kind == "user":
            return 1 + rows(str(self.data.get("text", "")))
        if self.kind == "text":
            return rows(str(self.data.get("text", ""))) + 1
        if self.kind == "tool":
            output = str(self.data.get("output", ""))
            shown = min(len(output.splitlines()), 6) if self.data.get("tool") == "run_command" else 0
            return 2 + shown + (8 if self.data.get("file") else 0)
        return 1


@dataclass
class HistoryTurn:
    """Um pedido do Senhor e tudo o que veio dele (ou eventos soltos antes do primeiro)."""

    events: list[HistoryEvent] = field(default_factory=list)

    def estimate(self, width: int) -> int:
        return sum(event.estimate(width) for event in self.events)

    @property
    def user_text(self) -> str:
        return next((str(e.data.get("text", "")) for e in self.events if e.kind == "user"), "")


def display_text(message: LLMMessage) -> str:
    """Texto que o Senhor digitou: sem menções anexadas, recursos MCP ou recall antigo."""
    if isinstance(message.content, str):
        text = message.content
    else:
        text = "".join(b.text or "" for b in message.blocks if b.type == "text")
    cut = min((text.find(marker) for marker in _ATTACHMENT_MARKERS if marker in text), default=-1)
    return (text[:cut] if cut >= 0 else text).strip()


def _flatten(content: str | list[Any] | None) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    return "\n".join(str(getattr(b, "text", None) or "") for b in content)


def _same_file(snapshot_path: str, tool_path: str) -> bool:
    if not tool_path:
        return False
    if snapshot_path == tool_path:
        return True
    clean = tool_path.removeprefix("./").lstrip("/")
    expanded = str(Path(tool_path).expanduser())
    return snapshot_path == expanded or snapshot_path.endswith("/" + clean)


def _inherited_label(text: str) -> str:
    first = text.strip().splitlines()[0] if text.strip() else ""
    if first.startswith("Resumo da daily anterior"):
        return "contexto herdado da daily anterior"
    match = re.search(r"a partir de '(.+?)'", first)
    if match:
        return f"contexto herdado de '{match.group(1)}'"
    if first.startswith("Branch arquivada"):
        return f"contexto herdado: {first}"
    return "contexto herdado"


def history_view(entries: list[TranscriptEntry]) -> list[HistoryTurn]:
    """A sessão inteira para a tela, desde o primeiro pedido, inclusive o que foi compactado."""
    turns: list[HistoryTurn] = [HistoryTurn()]
    conversation: list[LLMMessage] = []
    pending: dict[str, tuple[str, dict[str, Any]]] = {}
    held: list[HistoryEvent] = []  # linhas gravadas enquanto ferramentas rodavam
    files: list[FileSnapshot] = []
    absorb = 0
    seen_message = False

    def add(event: HistoryEvent) -> None:
        if event.kind == "user":
            turns.append(HistoryTurn())
        turns[-1].events.append(event)

    def take_file(tool: str, params: dict[str, Any]) -> dict[str, Any] | None:
        if tool not in ("write_file", "edit_file"):
            return None
        path = str(params.get("path", ""))
        for n, snap in enumerate(files):
            if snap.agent_id is None and _same_file(snap.path, path):
                files.pop(n)
                return {"path": snap.path, "before_sha": snap.before_sha, "after_sha": snap.after_sha}
        return None

    def on_message(message: LLMMessage) -> None:
        if message.role == MessageRole.USER:
            results = [b for b in message.blocks if b.type == "tool_result"]
            for block in results:
                tool, params = pending.pop(block.tool_use_id or "", ("", {}))
                add(
                    HistoryEvent(
                        "tool",
                        {
                            "tool": tool or "tool",
                            "params": params,
                            "success": not block.is_error,
                            "output": _flatten(block.content),
                            "file": take_file(tool, params),
                        },
                    )
                )
            if results and not pending:
                for event in held:
                    add(event)
                held.clear()
            if is_turn_start(message):
                text = display_text(message)
                if text and text != CONTINUE_TEXT:
                    add(HistoryEvent("user", {"text": text}))
            return
        if message.role != MessageRole.ASSISTANT:
            return
        reasoning = message.reasoning_content or "".join(
            b.thinking or "" for b in message.blocks if b.type == "thinking"
        )
        if reasoning.strip():
            add(HistoryEvent("thinking", {"text": reasoning}))
        text = "".join(b.text or "" for b in message.blocks if b.type == "text")
        if text.strip():
            add(HistoryEvent("text", {"text": text}))
        for block in message.blocks:
            if block.type == "tool_use" and block.id:
                pending[block.id] = (block.name or "", dict(block.input or {}))

    for entry in entries:
        if entry.kind == "message" and entry.message is not None:
            conversation.append(entry.message)
            if absorb:
                absorb -= 1
                continue
            seen_message = True
            on_message(entry.message)
        elif entry.kind == "compact" and entry.messages is not None:
            snapshot = list(entry.messages)
            if not seen_message:
                seed = snapshot
                if seed and seed[0].role == MessageRole.USER:
                    text = seed[0].text
                    add(HistoryEvent("inherited", {"label": _inherited_label(text), "text": text.strip()}))
                    seed = seed[2:] if len(seed) > 1 and seed[1].role == MessageRole.ASSISTANT else seed[1:]
                for message in seed:
                    on_message(message)
                seen_message = bool(seed) or seen_message
            elif snapshot != conversation[: len(snapshot)]:
                add(HistoryEvent("compacted", {}))
            conversation = snapshot
        elif entry.kind == "file_change" and entry.file is not None:
            files.append(entry.file)
        elif entry.kind == "meta" and entry.meta:
            meta = entry.meta
            if meta.get("event") == "thread_opened":
                add(HistoryEvent("thread", {"title": str(meta.get("title", "")), "id": str(meta.get("thread_id", ""))}))
            elif meta.get("event") == "context_note":
                absorb = int(meta.get("count", 0) or 0)
                add(HistoryEvent("note", {"label": str(meta.get("label", "")), "text": str(meta.get("text", ""))}))
            elif meta.get(DISPLAY_KEY) in DISPLAY_METHODS:
                event = HistoryEvent("line", {"method": meta[DISPLAY_KEY], "args": dict(meta.get("args") or {})})
                (held if pending else turns[-1].events).append(event)
    for event in held:
        add(event)
    return [turn for turn in turns if turn.events]


def workspace_slug(workspace: Path) -> str:
    """Nome de diretório estável e legível para um workspace."""
    import hashlib

    resolved = str(workspace.resolve())
    name = "".join(c if c.isalnum() else "-" for c in workspace.resolve().name) or "root"
    return f"{name}-{hashlib.sha256(resolved.encode()).hexdigest()[:10]}"
