"""v0.5.4 Sprint 1 — engine: detector de laço, checkpoint, turnos por origem e ``<ambiente>`` (CA-05)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from orion.core.engine import (
    DEFAULT_MAX_TURNS,
    LAYER_BREAK,
    LOOP_REPLAN_AT,
    LOOP_STOP_AT,
    ReActEngine,
    TurnCheckpoint,
    call_signature,
    compose_system,
    max_turns_for,
    split_layers,
)
from orion.core.event_bus import EventBus
from orion.gateway.models import MessageRole
from orion.governance.pep import AutonomyMode, PolicyEnforcementPoint
from orion.governance.permissions import WorkspaceScope
from orion.runtime.local_provider import LocalRuntimeProvider
from orion.runtime.session_env import SessionEnvironment, graphical_session, os_name
from tests.llm_script import ScriptedLLM, say, tool_results, use


@pytest.fixture()
def runtime(tmp_path: Path) -> LocalRuntimeProvider:
    scope = WorkspaceScope([tmp_path])
    return LocalRuntimeProvider(pep=PolicyEnforcementPoint(scope=scope, mode=AutonomyMode.FULLY_AUTO), scope=scope)


def engine(llm: Any, runtime: LocalRuntimeProvider | None, **kw: Any) -> ReActEngine:
    return ReActEngine(event_bus=EventBus(), llm=llm, runtime=runtime, max_turns=kw.pop("max_turns", 20), **kw)


class TestLoopDetector:
    async def test_third_repetition_asks_to_replan(self, runtime: LocalRuntimeProvider, tmp_path: Path) -> None:
        (tmp_path / "a.txt").write_text("A")
        read = use("read_file", {"path": str(tmp_path / "a.txt")})
        llm = ScriptedLLM(read, read, read, say("mudei de abordagem"))
        answer = await engine(llm, runtime).run("x")
        assert answer == "mudei de abordagem"
        third = tool_results(llm.requests[3][-1])[0]
        assert "replaneje" in str(third.content)
        second = tool_results(llm.requests[2][-1])[0]
        assert "replaneje" not in str(second.content)

    async def test_two_more_after_replan_stop_with_report(self, runtime: LocalRuntimeProvider, tmp_path: Path) -> None:
        (tmp_path / "a.txt").write_text("A")
        read = use("read_file", {"path": str(tmp_path / "a.txt")})
        seen: list[TurnCheckpoint] = []
        eng = engine(ScriptedLLM(read, repeat=True), runtime, on_checkpoint=lambda c: seen.append(c))
        answer = await eng.run("x")
        assert "Parei" in answer and "read_file" in answer and f"{LOOP_STOP_AT} vezes" in answer
        assert eng.checkpoint.stopped == "loop"
        assert len(eng.checkpoint.steps) == LOOP_STOP_AT == LOOP_REPLAN_AT + 2
        assert eng.checkpoint.model_calls == LOOP_STOP_AT
        assert seen and seen[-1].stopped == "loop"
        # A conversa fecha com o relatório do assistente (nunca dois pedidos seguidos).
        assert eng.messages[-1].role == MessageRole.ASSISTANT

    async def test_different_arguments_are_not_a_loop(self, runtime: LocalRuntimeProvider, tmp_path: Path) -> None:
        for i in range(6):
            (tmp_path / f"{i}.txt").write_text(str(i))
        script = [use("read_file", {"path": str(tmp_path / f"{i}.txt")}) for i in range(6)]
        eng = engine(ScriptedLLM(*script, say("ok")), runtime)
        assert await eng.run("x") == "ok"
        assert eng.checkpoint.stopped == "done"

    async def test_state_polling_tools_are_exempt(self) -> None:
        poll = use("bash_output", {"shell_id": "s1"})
        eng = engine(ScriptedLLM(*([poll] * 7), say("terminou")), None)
        assert await eng.run("x") == "terminou"

    def test_signature_is_canonical(self) -> None:
        assert call_signature("t", {"a": 1, "b": 2}) == call_signature("t", {"b": 2, "a": 1})
        assert call_signature("t", {"a": 1}) != call_signature("u", {"a": 1})

    async def test_max_turns_marks_checkpoint(self) -> None:
        from orion.core.errors import TurnBudgetExceeded

        script = [use("todo_write", {"todos": [{"content": str(i), "status": "pending"}]}) for i in range(3)]
        eng = engine(ScriptedLLM(*script), None, max_turns=3)
        with pytest.raises(TurnBudgetExceeded):
            await eng.run("x")
        assert eng.checkpoint.stopped == "max_turns"


class TestMaxTurns:
    def test_defaults_by_origin(self) -> None:
        assert max_turns_for("user") == 40
        assert max_turns_for("cron") == max_turns_for("loop") == 60
        assert max_turns_for("mission") == 150
        assert max_turns_for("desconhecida") == DEFAULT_MAX_TURNS["user"]

    def test_settings_override(self) -> None:
        assert max_turns_for("user", {"user": 55}) == 55
        assert max_turns_for("cron", {"user": 55}) == 60
        assert max_turns_for("user", {"user": 0}) == 40


class FakeEnv:
    def stable_block(self) -> str:
        return "<ambiente>\ncwd: /x\n</ambiente>"

    def volatile_line(self) -> str:
        return "<agora>2026-11-26 10:00 -03:00 (qui) · modo auto</agora>"


class TestEnvironment:
    def test_compose_puts_env_as_layer_and_now_at_the_end(self) -> None:
        system = compose_system(extra="AVISO", environment="<ambiente>a</ambiente>", now="<agora>t</agora>")
        layers = split_layers(system)
        assert "<ambiente>a</ambiente>" in layers[-2]
        assert layers[-1].startswith("AVISO") and "<agora>t</agora>" in layers[-1]
        assert system.rstrip().endswith("<<<ORION_SYSTEM_END>>>")
        assert system.index("<agora>") > system.index("AVISO")

    async def test_engine_sends_environment(self) -> None:
        llm = ScriptedLLM(say("oi"))
        await engine(llm, None, environment=FakeEnv()).run("x")
        assert "<ambiente>" in llm.systems[0] and "modo auto" in llm.systems[0]

    async def test_broken_environment_does_not_break_the_turn(self) -> None:
        class Broken:
            def stable_block(self) -> str:
                raise OSError("sem /etc")

            def volatile_line(self) -> str:
                return ""

        llm = ScriptedLLM(say("oi"))
        assert await engine(llm, None, environment=Broken()).run("x") == "oi"

    def test_session_environment_block(self, tmp_path: Path) -> None:
        release = tmp_path / "os-release"
        release.write_text('NAME="Ubuntu"\nPRETTY_NAME="Ubuntu 26.04 LTS"\n')
        mode = {"value": "auto"}
        clock = lambda: datetime(2026, 11, 26, 9, 5, tzinfo=timezone(timedelta(hours=-3)))  # noqa: E731
        env = SessionEnvironment(
            cwd=tmp_path / "repo",
            home=tmp_path,
            mode=lambda: mode["value"],
            tools=lambda: ["read_file", "launch_app", "screenshot"],
            env={"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "GNOME"},
            clock=clock,
            os_release=release,
        )
        block = env.stable_block()
        assert f"cwd: {tmp_path / 'repo'}" in block and f"HOME: {tmp_path}" in block
        assert "Ubuntu 26.04 LTS" in block and "wayland (WAYLAND_DISPLAY=wayland-0), GNOME" in block
        assert "launch_app, screenshot" in block
        assert env.volatile_line() == "<agora>2026-11-26 09:05 -03:00 (qui) · modo auto</agora>"
        mode["value"] = "full"
        assert "modo full" in env.volatile_line()
        assert env.stable_block() is block  # congelado por sessão
        assert len(block.split()) + len(env.volatile_line().split()) < 90  # ~120 tokens

    def test_no_display(self, tmp_path: Path) -> None:
        env = SessionEnvironment(cwd=tmp_path, home=tmp_path, env={}, os_release=tmp_path / "nada")
        assert "sem sessão gráfica" in env.stable_block()
        assert graphical_session({}) == "nenhuma (sem DISPLAY)"
        assert graphical_session({"DISPLAY": ":0"}).startswith("x11")
        assert os_name(tmp_path / "nada")  # sem os-release: só o kernel

    def test_layer_break_is_separator(self) -> None:
        assert LAYER_BREAK in compose_system(environment="<ambiente/>")
