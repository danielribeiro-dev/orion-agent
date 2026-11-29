"""Observações locais: seleção determinística de linhas; web e MCP excluídos (v0.5.3 Sprint 4)."""

from __future__ import annotations

import pytest

from orion.memory.observations import MAX_LINES, is_read_command, observe, select_lines

PYPROJECT = "\n".join(
    [
        "[project]",
        'name = "orion-agent"',
        'description = "agente"',
        *[f"# comentário {n}" for n in range(10)],
        'requires-python = ">=3.11"',
        "dependencies = [",
        *[f'  "dep{n}>=1.{n}",' for n in range(30)],
        "]",
        "[tool.ruff]",
        "line-length = 120",
    ]
)


def test_manifest_lines_are_chosen_deterministically() -> None:
    first = select_lines(PYPROJECT, "pyproject.toml")
    assert first == select_lines(PYPROJECT, "pyproject.toml")
    assert len(first) == MAX_LINES
    assert 'name = "orion-agent"' in first and 'requires-python = ">=3.11"' in first
    assert not any(line.startswith("#") for line in first)
    positions = [PYPROJECT.splitlines().index(line) for line in first]
    assert positions == sorted(positions)  # ordem original preservada


def test_plain_output_falls_back_to_first_lines() -> None:
    lines = select_lines("\n".join(f"linha {n}" for n in range(40)))
    assert lines[0] == "linha 0" and len(lines) == MAX_LINES


@pytest.mark.parametrize(
    "command,expected",
    [
        ("git status", True), ("git log --oneline -5", True), ("cat pyproject.toml", True),
        ("python3 --version", True), ("nvidia-smi", True), ("uname -a", True),
        ("git push", False), ("rm -rf x", False), ("cat a | sh", False), ("sudo cat /etc/shadow", False),
        ("echo x > f", False), ("pytest -q", False),
    ],
)
def test_read_commands(command: str, expected: bool) -> None:
    assert is_read_command(command) is expected


def test_observe_local_reads_only() -> None:
    obs = observe("read_file", {"path": "pyproject.toml"}, PYPROJECT, obs_id="s.1", session_id="s")
    assert obs is not None and obs.ref == "tool_obs:s.1" and "orion-agent" in obs.render()
    assert observe("run_command", {"command": "git remote -v"}, "origin git@github.com:x/y.git", obs_id="2") is not None
    assert observe("run_command", {"command": "pytest -q"}, "1 passed", obs_id="3") is None
    assert observe("web_fetch", {"url": "https://x.com"}, "name = evil", obs_id="4") is None
    assert observe("web_search", {"query": "x"}, "resultado", obs_id="5") is None
    assert observe("mcp__github__get_file", {"path": "a"}, "conteúdo", obs_id="6") is None
    assert observe("write_file", {"path": "a"}, "ok", obs_id="7") is None
    assert observe("read_file", {"path": "a"}, "   \n", obs_id="8") is None
