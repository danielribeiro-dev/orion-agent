"""Histórico visível ao entrar numa sessão (v0.5.3 Sprint 4, CA-26).

A conversa inteira é refeita na tela a partir das entradas cruas do JSONL
(:func:`orion.sessions.transcript.history_view`), com os mesmos métodos do renderer de um turno
ao vivo: o visual é o mesmo. Custo zero: só leitura local, nenhuma chamada ao modelo.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from orion.sessions.transcript import HistoryTurn
from orion.tui.diff_viewer import FileDiff

DiffFor = Callable[[dict[str, Any]], FileDiff | None]


def no_diff(_file: dict[str, Any]) -> FileDiff | None:
    return None


def apply_turn(renderer: Any, turn: HistoryTurn, diff_for: DiffFor = no_diff) -> None:
    """Um turno antigo no renderer (``StreamRenderer`` no modo clássico, ``ScreenRenderer``)."""
    for event in turn.events:
        data = event.data
        if event.kind == "user":
            renderer.history_user(str(data.get("text", "")))
        elif event.kind == "thinking":
            renderer.history_reasoning(str(data.get("text", "")))
        elif event.kind == "text":
            renderer.history_text(str(data.get("text", "")))
        elif event.kind == "tool":
            file = data.get("file")
            diff = None
            if isinstance(file, dict):
                try:
                    diff = diff_for(file)
                except Exception:  # blob ausente: o card sai sem o diff
                    diff = None
            renderer.history_tool(
                str(data.get("tool", "")),
                dict(data.get("params") or {}),
                bool(data.get("success", True)),
                str(data.get("output", "")),
                diff,
            )
        elif event.kind == "line":
            renderer.history_line(str(data.get("method", "")), dict(data.get("args") or {}))
        elif event.kind in ("compacted", "inherited", "thread", "note"):
            label = str(data.get("label") or data.get("title") or "")
            renderer.history_marker(event.kind, label, str(data.get("text", "")))
    renderer.close()


def print_history(renderer: Any, turns: list[HistoryTurn], diff_for: DiffFor = no_diff) -> None:
    """Modo clássico: o histórico vai para o scrollback antes do prompt."""
    for turn in turns:
        apply_turn(renderer, turn, diff_for)


def blob_diff(store: Any, session_id: str) -> DiffFor:
    """Diff de um ``file_change`` a partir dos blobs da sessão (os mesmos do ``/rewind``)."""
    from orion.tui.diff_viewer import diff_texts

    def diff_for(file: dict[str, Any]) -> FileDiff | None:
        after_sha = file.get("after_sha")
        if not after_sha:
            return None
        before_sha = file.get("before_sha")
        before = store.get_blob(session_id, before_sha) if before_sha else ""
        after = store.get_blob(session_id, after_sha)
        return diff_texts(before, after, str(file.get("path", "")))

    return diff_for
