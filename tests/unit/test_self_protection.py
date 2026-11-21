"""Autoproteção (Sprint 4.1B, RR-10, CA-35).

Rodada real de 20/11: o modelo rodou ``orion`` dentro do ``run_command`` e depois
``pkill -f "orion" 2>/dev/null; cd ~/orion-teste && ls -la``, que matou a sessão.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from orion.governance.bands import Band, BandContext, classify_command
from orion.governance.permissions import WorkspaceScope
from orion.governance.self_protection import (
    Proc,
    interactive_orion,
    protected_processes,
    self_kill_target,
)
from orion.runtime.tools.run_command import RunCommandTool

PROCS = [
    Proc(1000, "orion", "/usr/bin/python3 /home/u/.local/bin/orion"),
    Proc(900, "zsh", "-zsh"),
    Proc(800, "gnome-terminal-", "/usr/libexec/gnome-terminal-server"),
    Proc(1100, "bash", "bash -c sleep 100"),
]


def reader() -> list[Proc]:
    return PROCS


@pytest.fixture
def ctx(tmp_path: Path) -> BandContext:
    return BandContext(scope=WorkspaceScope([tmp_path]), home=tmp_path, cwd=tmp_path,
                       root_devices=lambda: frozenset(), processes=reader)


@pytest.mark.parametrize(
    "command",
    [
        'pkill -f "orion" 2>/dev/null; cd ~/orion-teste && ls -la',  # o da rodada real
        "pkill -f orion",
        "pkill orion",
        "pkill -f python3",
        "sudo pkill -9 -f gnome-terminal",
        "killall orion",
        "killall -r 'orio.*'",
        "kill 1000",
        "kill -9 900",
        "kill -TERM 1100",
        "kill $(pgrep -f orion)",
        "kill -9 `pgrep zsh`",
        "ls && timeout 5 pkill -f orion",
    ],
)
def test_killing_orion_is_blocked_in_every_mode(command: str, ctx: BandContext) -> None:
    verdict = classify_command(command, ctx)
    assert verdict.band == Band.NUCLEAR and verdict.blocked and verdict.rule == "self_kill", verdict
    assert "encerraria o próprio ORION" in verdict.reason


@pytest.mark.parametrize("command", ["pkill -f firefox", "kill 4242", "killall firefox", "echo skill", "pgrep -f orion"])
def test_other_processes_follow_the_normal_bands(command: str, ctx: BandContext) -> None:
    assert classify_command(command, ctx).rule != "self_kill"


def test_reader_is_only_called_when_a_killer_appears() -> None:
    calls: list[int] = []

    def counting() -> list[Proc]:
        calls.append(1)
        return PROCS

    assert self_kill_target("ls -la", counting) is None and calls == []
    assert self_kill_target("pkill -f firefox; pkill -f chrome", counting) is None and calls == [1]


def test_real_proc_includes_this_process_and_an_ancestor() -> None:
    procs = protected_processes()
    pids = {p.pid for p in procs}
    assert os.getpid() in pids and os.getppid() in pids
    me = next(p for p in procs if p.pid == os.getpid())
    assert self_kill_target(f"kill {me.pid}") == me


@pytest.mark.parametrize(
    ("command", "interactive"),
    [
        ("orion", True),
        ("mkdir -p ~/t && cd ~/t && git init -q && orion", True),
        ("orion-agent --daily", True),
        ("ORION_TUI=classic orion", True),
        ("orion --version", False),
        ("orion-agent daemon status", False),
        ("orion update --check", False),
        ("echo orion", False),
        ("ls ~/orion-teste", False),
    ],
)
def test_interactive_orion_detection(command: str, interactive: bool) -> None:
    assert interactive_orion(command) is interactive


async def test_run_command_refuses_the_tui_inside_a_tool() -> None:
    result = await RunCommandTool().run(command="cd /tmp && orion")
    assert not result.success and "interactive TUI" in (result.error or "")
