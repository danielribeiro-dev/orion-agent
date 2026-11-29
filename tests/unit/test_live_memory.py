"""Transparência, diretivas, recall fora do transcript e auto-recall por FTS5 (v0.5.3 Sprint 4)."""

from __future__ import annotations

from pathlib import Path

import pytest

from orion.memory.auto_recall import AutoRecall
from orion.memory.facts_store import FactsStore
from orion.memory.models import FactEntry, FactStatus
from orion.sessions.transcript import replay
from tests.memory_eval.test_memory_eval import Steward, add, session


@pytest.fixture
def user_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "u"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    return home


class TestTransparency:
    async def test_learned_line_undo_and_daily_card(self, user_home: Path) -> None:
        s, _ = session(user_home, ["anotado", "bom dia"], Steward(add("user.call_sign", "Chefe")))
        assert s.memory is not None
        await s.run_turn("me chame de Chefe")
        s.memory.flush()
        await s.run_turn("bom dia")
        text = s.console.file.getvalue()  # type: ignore[attr-defined]
        assert "● aprendi: user.call_sign = Chefe" in text and "/memory undo desfaz" in text
        record = s.session_index.get(s.daily_id or "")  # type: ignore[union-attr]
        assert record is not None and "user.call_sign = Chefe" in (record.card or {}).get("learned", [])
        assert s.undo_learned().startswith("Esquecido: user.call_sign = Chefe")
        fact = s.facts.get("user.call_sign")  # type: ignore[union-attr]
        assert fact is not None and fact.status == FactStatus.DEPRECATED and fact.source == "user"
        assert s.undo_learned() == "Nada aprendido para desfazer."
        assert any(sig.kind == "learned_undo" for sig in s.memory.signals.since(0))  # type: ignore[union-attr]
        entries = s.sessions.load(s.session_id)
        assert any((e.meta or {}).get("display") == "learned" for e in entries)  # reaparece ao reabrir
        s.shutdown()

    async def test_memory_undo_command(self, user_home: Path) -> None:
        from orion.tui.commands import CommandContext, CommandRegistry

        s, _ = session(user_home, ["ok"], Steward(add("editor", "helix")))
        await s.run_turn("lembra: uso o helix")
        s.memory.flush()  # type: ignore[union-attr]
        s._end_memory_turn()  # noqa: SLF001 - mostra a linha "aprendi"
        result = await CommandRegistry.discover().dispatch(
            "/memory undo", CommandContext(session=s, console=s.console, clear_screen=lambda: None)
        )
        assert result.success and "editor = helix" in result.output_message
        s.shutdown()


class TestDirectives:
    async def test_exact_and_topic_triggers_enter_the_turn_without_tokens(self, user_home: Path) -> None:
        s, provider = session(user_home, ["ok", "ok", "ok"])
        assert s.facts is not None
        s.facts.upsert(
            FactEntry(key="deploy_tests", value="Rode a suíte de testes antes de qualquer deploy.", category="DIRECTIVE",
                      status=FactStatus.CONFIRMED, source="user", trigger="deploy")
        )
        s.facts.upsert(
            FactEntry(key="banco_backup", value="Faça backup antes de migrar o banco.", category="directive",
                      status=FactStatus.CONFIRMED, source="user", trigger="~migração banco")
        )
        await s.run_turn("faz o deploy de produção")
        await s.run_turn("vamos começar a migração do banco")
        await s.run_turn("bom dia")
        sent = [r.messages[-1].text for r in provider.requests]
        assert "Rode a suíte de testes antes de qualquer deploy." in sent[0]
        assert "Faça backup antes de migrar o banco." in sent[1] and "deploy" not in sent[1]
        assert "standing directives" not in sent[2]
        s.shutdown()


class TestRecallOutsideTranscript:
    async def test_recall_goes_to_the_call_but_only_refs_are_persisted(self, user_home: Path) -> None:
        s, provider = session(user_home, ["ok", "ok"])
        assert s.facts is not None

        class FakeRecall:
            last_refs: list[str] = []
            project = None

            async def recall(self, query: str, session_id: str = "", exclude: frozenset[int] = frozenset()) -> str:
                self.last_refs = ["fact:7", "timeline:3"]
                return "Memória relevante: o Senhor usa Postgres 16."

            async def remember(self, text: str, session_id: str) -> None:
                return None

        s.recall = FakeRecall()  # type: ignore[assignment]
        await s.run_turn("qual banco eu uso?")
        assert "<recalled_context>" in provider.requests[0].messages[-1].text
        entries = s.sessions.load(s.session_id)
        persisted = [m.text for m in replay(entries)]
        assert not any("recalled_context" in t for t in persisted) and persisted[0] == "qual banco eu uso?"
        assert any((e.meta or {}).get("refs") == ["fact:7", "timeline:3"] for e in entries)
        await s.run_turn("e o editor?")
        second = provider.requests[1].messages
        assert sum("recalled_context" in m.text for m in second) == 1  # só no pedido atual
        s.shutdown()


class TestAutoRecallFts:
    async def test_facts_by_fts_excluding_the_core(self, tmp_path: Path) -> None:
        store = FactsStore(tmp_path / "facts.db")
        store.initialize()
        db = store.upsert(FactEntry(key="db_engine", value="Postgres 16", status=FactStatus.CONFIRMED, source="user"))
        store.upsert(FactEntry(key="editor", value="neovim"))
        store.upsert(FactEntry(key="banco_legado", value="Oracle no servidor antigo"))
        recall = AutoRecall(tmp_path / "timeline.db", store)
        text = await recall.recall("qual o banco? postgres ou oracle?")
        assert "Postgres 16" in text and "Oracle" in text and "neovim" not in text
        assert f"fact:{db.id}" in recall.last_refs
        without_core = await recall.recall("postgres", exclude=frozenset({int(db.id or 0)}))
        assert "Postgres 16" not in without_core
        store.close()


@pytest.mark.asyncio
async def test_fullscreen_u_undoes_only_right_after_a_learned_line(tmp_path: Path) -> None:
    from tests.unit.test_screen_app import running

    async with running(tmp_path) as (screen, session_obj, send):
        undone: list[bool] = []
        session_obj.undo_learned = lambda: (undone.append(True), "Esquecido: editor = helix")[1]  # type: ignore[attr-defined]
        assert not screen._can_undo_learned()  # noqa: SLF001 - sem linha "aprendi": u é texto
        screen.renderer.learned("editor = helix")
        assert screen._can_undo_learned()  # noqa: SLF001
        screen.buffer.text = "us"
        assert not screen._can_undo_learned()  # noqa: SLF001 - digitando: u é texto
        screen.buffer.text = ""
        screen.undo_learned()
        assert undone == [True] and screen.renderer.learned_at is None
        lines, _ = screen.visible_lines(100, 20)
        assert any("Esquecido: editor = helix" in "".join(f[1] for f in line) for line in lines)
