"""Sinais implícitos: PEP, /undo, edição do Senhor por hash, reformulação (v0.5.3 Sprint 4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from orion.memory.signals import EditWatcher, SignalStore, diff_summary, is_rewrite_request
from tests.unit.test_agent_session import ScriptedProvider, call
from tests.unit.test_daily import make_session


@pytest.fixture
def user_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "u"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    return home


class TestStore:
    def test_record_since_and_activity_aggregates(self, tmp_path: Path) -> None:
        store = SignalStore(tmp_path / "facts.db")
        first = store.record("pep_denied", "run_command rm -rf build", session_id="s1")
        store.record("undo", "edição de a.py", session_id="s2")
        assert [s.kind for s in store.since(0)] == ["pep_denied", "undo"]
        assert [s.id for s in store.since(first)] == [first + 1]
        assert store.since(0, session_id="s1")[0].ref == f"signal:{first}"
        with pytest.raises(ValueError):
            store.record("keylogger", "x")
        start = datetime(2026, 11, 16, 13, 0, tzinfo=UTC)
        store.touch_activity(start)
        store.touch_activity(start + timedelta(minutes=10))
        store.touch_activity(start + timedelta(hours=3))  # pausa longa não conta como ativo
        day = store.activity(start.astimezone().date().isoformat())
        assert day is not None and day["turns"] == 3 and day["active_s"] == 600
        store.close()

    def test_rewrite_requests(self) -> None:
        assert is_rewrite_request("mais curto, por favor") and is_rewrite_request("refaz sem tabela")
        assert not is_rewrite_request("roda os testes")


class TestEditWatcher:
    def test_user_edit_is_detected_by_hash_with_short_diff(self, tmp_path: Path) -> None:
        target = tmp_path / "a.py"
        target.write_text("x = 1\n")
        watcher = EditWatcher()
        watcher.agent_wrote(target, "x = 1\n")
        assert watcher.check() == []  # nada mudou
        target.write_text("x = 2\ny = 3\n")
        [(path, diff)] = watcher.check()
        assert path == target and "-x = 1" in diff and "+x = 2" in diff
        assert watcher.check() == []  # verificado uma vez

    def test_diff_is_capped(self) -> None:
        summary = diff_summary("", "\n".join(str(n) for n in range(50)), "f")
        assert summary.count("\n") == 21 and "+30 linhas" in summary


class TestSessionSignals:
    async def test_pep_undo_edit_and_reformulation_become_signals(self, user_home: Path) -> None:
        repo = user_home / "proj"
        repo.mkdir()
        target = repo / "nota.txt"
        answers = iter(["n", "y", "a"])

        async def ask(action: Any, level: Any) -> Any:
            return next(answers)

        provider = ScriptedProvider(
            [
                call("write_file", path=str(target), content="v1\n"),
                call("run_command", command="python3 -c 'print(1)'"),
                call("run_command", command="python3 -c 'print(2)'"),
                call("run_command", command="python3 -c 'print(3)'"),
                "feito",
                "ok",
            ]
        )
        session = make_session(user_home, repo, replies=[])
        session._provider_factory = lambda spec: provider  # type: ignore[assignment]
        session._ask_pep = ask
        await session.run_turn("escreve a nota e roda uns comandos")
        target.write_text("v1 editado pelo Senhor\n")
        await session.run_turn("valeu")
        assert session.memory is not None and session.memory.signals is not None
        kinds = [s.kind for s in session.memory.signals.since(0)]
        assert {"pep_denied", "pep_approved", "pep_always", "user_edit"} <= set(kinds)
        edit = next(s for s in session.memory.signals.since(0) if s.kind == "user_edit")
        assert "+v1 editado pelo Senhor" in edit.detail
        assert await session.undo_latest() is not None  # /undo vira sinal
        session.memory.interrupted("faz um relatório enorme")
        session.memory.on_user("faz um resumo curto", 99)
        kinds = [s.kind for s in session.memory.signals.since(0)]
        assert "undo" in kinds and "interrupt" in kinds
        session.shutdown()
