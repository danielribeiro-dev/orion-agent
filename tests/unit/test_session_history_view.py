"""Histórico visível ao entrar numa sessão (v0.5.3 Sprint 4, CA-26)."""

from __future__ import annotations

import io
import time
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from orion.core.engine import CONTINUE_MESSAGE
from orion.gateway.models import ContentBlock, LLMMessage, MessageRole
from orion.sessions.transcript import (
    CONTINUE_TEXT,
    FileSnapshot,
    HistoryTurn,
    TranscriptEntry,
    history_view,
)
from orion.tui.history import apply_turn, no_diff
from orion.tui.screen.transcript import plain
from orion.tui.stream_renderer import COMPACTED_LINE, StreamRenderer
from orion.tui.theme import get_orion_theme
from tests.unit.test_agent_session import call
from tests.unit.test_daily import Clock, make_session
from tests.unit.test_screen_app import running


def user(text: str) -> TranscriptEntry:
    return TranscriptEntry.of_message(LLMMessage(role=MessageRole.USER, content=text))


def assistant(text: str) -> TranscriptEntry:
    return TranscriptEntry.of_message(LLMMessage(role=MessageRole.ASSISTANT, content=text))


def tool_turn(tool_id: str, name: str, params: dict[str, Any], output: str, *, error: bool = False) -> list[TranscriptEntry]:
    use = LLMMessage(
        role=MessageRole.ASSISTANT,
        content=[ContentBlock.of_text("vou olhar"), ContentBlock(type="tool_use", id=tool_id, name=name, input=params)],
    )
    result = LLMMessage(
        role=MessageRole.USER,
        content=[ContentBlock(type="tool_result", tool_use_id=tool_id, content=output, is_error=error)],
    )
    return [TranscriptEntry.of_message(use), TranscriptEntry.of_message(result)]


def kinds(turns: list[HistoryTurn]) -> list[str]:
    return [e.kind for t in turns for e in t.events]


def pair(text: str) -> list[LLMMessage]:
    return [LLMMessage(role=MessageRole.USER, content=text), LLMMessage(role=MessageRole.ASSISTANT, content="Entendido.")]


class TestHistoryView:
    def test_compaction_keeps_old_turns_visible_and_marks_the_cut(self) -> None:
        entries = [
            TranscriptEntry.of_meta(session_id="s"),
            user("pedido um"),
            *tool_turn("t1", "run_command", {"command": "ls"}, "a\nb"),
            assistant("feito um"),
            TranscriptEntry.of_meta(display="turn_summary", args={"seconds": 1.5, "tokens": 10, "cost_usd": 0.0, "tools": 1}),
            TranscriptEntry.of_compact(pair("[Resumo da conversa anterior]\npedido um")),
            user("pedido dois"),
            assistant("feito dois"),
        ]
        turns = history_view(entries)
        assert [t.user_text for t in turns] == ["pedido um", "pedido dois"]
        assert kinds(turns) == ["user", "text", "tool", "text", "line", "compacted", "user", "text"]
        tool = turns[0].events[2].data
        assert tool["tool"] == "run_command" and tool["output"] == "a\nb" and tool["success"]

    def test_failed_turn_rollback_is_not_a_compaction(self) -> None:
        first = [user("um"), assistant("r1")]
        entries = [
            *first,
            user("dois"),
            TranscriptEntry.of_meta(display="error", args={"message": "Falha no turno: rede"}),
            TranscriptEntry.of_compact([e.message for e in first if e.message is not None]),
        ]
        turns = history_view(entries)
        assert "compacted" not in kinds(turns)
        assert turns[-1].user_text == "dois" and turns[-1].events[-1].data["method"] == "error"

    def test_seed_is_an_inherited_block_and_thread_tail_stays_visible(self) -> None:
        daily = history_view([TranscriptEntry.of_compact(pair("Resumo da daily anterior (contexto, não é um pedido):\nontem"))])
        assert kinds(daily) == ["inherited"]
        assert daily[0].events[0].data["label"] == "contexto herdado da daily anterior"
        seed = [
            *pair("Thread 'Banco' aberta a partir de 'Daily 16/11/2026 (segunda)'."),
            LLMMessage(role=MessageRole.USER, content="vamos migrar"),
            LLMMessage(role=MessageRole.ASSISTANT, content="certo"),
        ]
        thread = history_view([TranscriptEntry.of_compact(seed), user("e agora?"), assistant("agora isto")])
        assert kinds(thread) == ["inherited", "user", "text", "user", "text"]
        assert thread[0].events[0].data["label"] == "contexto herdado de 'Daily 16/11/2026 (segunda)'"

    def test_thread_link_note_and_attachments(self) -> None:
        entries = [
            TranscriptEntry.of_meta(event="thread_opened", thread_id="abc", title="Banco"),
            user("olha isto\n\n<file path=\"@a.py\">\nprint(1)\n</file>"),
            user("e isto\n\n<recalled_context>\nfato\n</recalled_context>"),
            user(CONTINUE_TEXT),
            TranscriptEntry.of_meta(event="context_note", count=2, label="Checkpoint da thread 'X':", text="Checkpoint da thread 'X':\nfeito"),
            user("Checkpoint da thread 'X':\nfeito"),
            assistant("Entendido."),
        ]
        turns = history_view(entries)
        assert kinds(turns) == ["thread", "user", "user", "note"]
        assert [t.user_text for t in turns[1:]] == ["olha isto", "e isto"]
        assert turns[0].events[0].data["title"] == "Banco"
        assert CONTINUE_TEXT == CONTINUE_MESSAGE

    def test_file_change_becomes_the_diff_of_its_edit(self) -> None:
        entries = [
            user("edita"),
            *tool_turn("t1", "edit_file", {"path": "src/a.py"}, "ok")[:1],
            TranscriptEntry.of_file(FileSnapshot(path="/w/src/a.py", before_sha="b", after_sha="c")),
            TranscriptEntry.of_meta(display="agent_line", args={"text": "● 1 arquivo no lixo do ORION · /undo x"}),
            *tool_turn("t1", "edit_file", {"path": "src/a.py"}, "ok")[1:],
        ]
        turns = history_view(entries)
        events = turns[0].events
        assert [e.kind for e in events] == ["user", "text", "tool", "line"]  # linha depois do card
        assert events[2].data["file"] == {"path": "/w/src/a.py", "before_sha": "b", "after_sha": "c"}


def classic() -> tuple[StreamRenderer, io.StringIO]:
    buffer = io.StringIO()
    console = Console(file=buffer, width=90, theme=get_orion_theme(), force_terminal=False)
    return StreamRenderer(console), buffer


class TestRendering:
    def test_classic_prints_the_same_cards(self) -> None:
        renderer, out = classic()
        turns = history_view(
            [
                user("pedido um"),
                *tool_turn("t1", "run_command", {"command": "ls -la"}, "\n".join(f"l{n}" for n in range(9))),
                assistant("**feito**"),
                TranscriptEntry.of_meta(display="warn", args={"message": "failover para outro modelo"}),
                TranscriptEntry.of_compact(pair("resumo")),
            ]
        )
        recorded: list[str] = []
        renderer.on_record = lambda method, args: recorded.append(method)
        for turn in turns:
            apply_turn(renderer, turn)
        text = out.getvalue()
        assert "❯ pedido um" in text and "Bash" in text and "ls -la" in text and "+4 linhas ocultas" in text
        assert "feito" in text and "! failover para outro modelo" in text and COMPACTED_LINE in text
        assert recorded == []  # reaplicar o histórico não grava de novo

    @pytest.mark.asyncio
    async def test_fullscreen_opens_300_turns_fast_and_reaches_the_first(self, tmp_path: Path) -> None:
        entries: list[TranscriptEntry] = []
        for n in range(300):
            entries += [user(f"pedido {n}"), *tool_turn(f"t{n}", "run_command", {"command": f"seq {n}"}, "1\n2"), assistant(f"resposta **{n}**\n\n- item\n- item")]
        async with running(tmp_path) as (screen, _session, _send):
            started = time.perf_counter()
            turns = history_view(entries)
            screen.load_history(turns, no_diff, reset=True)
            lines, _ = screen.visible_lines(100, 30)
            elapsed = time.perf_counter() - started
            assert elapsed < 0.3, f"abrir 300 turnos levou {elapsed:.3f}s"
            assert "resposta 299" in plain(lines)
            deferred = sum(1 for c in screen.transcript.snapshot() if c.deferred)
            assert deferred > 280  # só o fim foi montado
            screen.scroll(10**7)  # rola até o topo: monta ao passar
            top, _ = screen.visible_lines(100, 30)
            assert "pedido 0" in plain(top) and screen.offset > 0
            screen.toggle_full_view()
            screen.search("pedido 0")
            assert screen.matches  # Ctrl+O e a busca alcançam todo o histórico

    @pytest.mark.asyncio
    async def test_fullscreen_marks_and_collapsible_output(self, tmp_path: Path) -> None:
        turns = history_view(
            [
                TranscriptEntry.of_compact(pair("Resumo da daily anterior (contexto, não é um pedido):\nontem fizemos X")),
                user("roda"),
                *tool_turn("t1", "run_command", {"command": "seq 20"}, "\n".join(str(n) for n in range(20))),
                TranscriptEntry.of_meta(event="thread_opened", thread_id="abc", title="Banco"),
            ]
        )
        async with running(tmp_path) as (screen, _session, _send):
            screen.load_history(turns, no_diff, reset=True)
            lines, _ = screen.visible_lines(100, 60)
            text = plain(lines)
            assert "› contexto herdado da daily anterior" in text and "ontem fizemos X" not in text
            assert "❯ roda" in text and "+15 linhas ocultas" in text and "› thread aberta: Banco" in text
            inherited = next(c for c in screen.transcript.snapshot() if c.kind == "marker" and c.collapsible)
            screen.transcript.toggle(inherited)
            assert "ontem fizemos X" in plain(screen.visible_lines(100, 60)[0])
            output = next(c for c in screen.transcript.snapshot() if c.kind == "output")
            assert output.collapsible  # Alt+E / clique abrem a saída do tool_result


class FakeTui:
    def __init__(self) -> None:
        self.loads: list[tuple[list[str], bool]] = []

    def load_history(self, turns: list[HistoryTurn], diff_for: Any, *, reset: bool = False) -> None:
        self.loads.append(([t.user_text for t in turns], reset))


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    return Clock(monkeypatch)


@pytest.fixture
def user_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "u"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    return home


class TestSessionRedraws:
    async def test_open_resume_switch_and_rollover_redraw(self, user_home: Path, clock: Clock) -> None:
        repo = user_home / "proj"
        repo.mkdir()
        other = make_session(user_home, repo, replies=["feito"])
        await other.run_turn("revisar o compactador")

        session = make_session(user_home, replies=["bom dia, Senhor", "r2", "r3"])
        tui = FakeTui()
        session.tui = tui
        await session.run_turn("bom dia")
        assert tui.loads == []  # a interface ainda não desenhou: troca não redesenha
        session.show_history()
        # O bloco sem pedido é o link "thread aberta" da sessão do repositório, gravado na daily.
        assert tui.loads == [(["", "bom dia"], False)]

        session.resume(other.session_id)
        assert tui.loads[-1] == (["revisar o compactador"], True)
        session.switch_session("daily")
        assert tui.loads[-1] == (["", "bom dia"], True)

        clock.set(2026, 11, 17, 9, 0)
        await session.run_turn("novo dia")
        assert session.session_id == "daily-2026-11-17"
        assert tui.loads[-1] == ([""], True)  # só o contexto herdado da daily anterior

    async def test_branch_at_end_of_turn_redraws_with_the_tail(self, user_home: Path, clock: Clock) -> None:
        session = make_session(
            user_home,
            replies=["r1", call("session_branch", title="Banco", reason="tópico"), "Abri a thread."],
        )
        tui = FakeTui()
        session.tui = tui
        session.show_history()
        await session.run_turn("pedido um")
        await session.run_turn("vamos migrar o banco")
        assert session.session_kind == "thread"
        assert tui.loads[-1] == (["", "pedido um", "vamos migrar o banco"], True)

    async def test_classic_prints_history_and_lines_are_recorded(self, user_home: Path, clock: Clock) -> None:
        first = make_session(user_home, replies=["oi, Senhor"])
        await first.run_turn("bom dia")
        first.renderer.warn("aviso que deve voltar")
        second = make_session(user_home)
        second.show_history()
        out = second.console.file.getvalue()  # type: ignore[attr-defined]
        assert "❯ bom dia" in out and "oi, Senhor" in out and "! aviso que deve voltar" in out


class TestDiffsFromBlobs:
    async def test_reopened_session_shows_the_file_diff(self, user_home: Path, clock: Clock) -> None:
        repo = user_home / "proj"
        repo.mkdir()
        target = repo / "nota.txt"
        target.write_text("linha antiga\n")
        first = make_session(
            user_home,
            repo,
            replies=[call("edit_file", path=str(target), target="linha antiga", replacement="linha nova"), "Editei."],
        )
        await first.run_turn("troca a linha da nota")
        second = make_session(user_home, repo)
        second.resume(first.session_id)
        second.show_history()
        out = second.console.file.getvalue()  # type: ignore[attr-defined]
        assert "❯ troca a linha da nota" in out and "Edit" in out and "nota.txt" in out
        assert "linha antiga" in out and "linha nova" in out  # diff refeito dos blobs do /rewind

    def test_missing_blob_drops_only_the_diff(self, tmp_path: Path) -> None:
        from orion.sessions.store import JsonlSessionStore
        from orion.tui.history import blob_diff

        store = JsonlSessionStore(tmp_path / "sessions", tmp_path)
        diff_for = blob_diff(store, "s1")
        assert diff_for({"path": "a", "after_sha": None}) is None
        renderer, out = classic()
        turns = history_view(
            [
                user("edita"),
                *tool_turn("t1", "write_file", {"path": "a.txt"}, "ok")[:1],
                TranscriptEntry.of_file(FileSnapshot(path=str(tmp_path / "a.txt"), after_sha="sumiu")),
                *tool_turn("t1", "write_file", {"path": "a.txt"}, "ok")[1:],
            ]
        )
        apply_turn(renderer, turns[-1], diff_for)
        assert "Write" in out.getvalue()
