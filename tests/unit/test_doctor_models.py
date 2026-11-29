"""``/doctor`` mostra os modelos por função e o catálogo (ADR-053, Sprint 4.1A, CA-31)."""

from __future__ import annotations

import io
import shutil
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from rich.console import Console

from orion.gateway.catalog import ModelCatalog
from orion.gateway.errors import RateLimitError
from orion.settings.models import ModelRoles
from orion.tui.commands.base import CommandContext
from orion.tui.commands.operation import _model_checks
from orion.tui.commands.registry import CommandRegistry
from orion.tui.session import AgentSession
from orion.tui.status_bar import SessionStatusBar
from orion.tui.theme import get_orion_theme

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "openrouter_models_20261120.json"


@pytest.fixture
def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AgentSession:
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    console = Console(file=io.StringIO(), width=220, theme=get_orion_theme())
    return AgentSession(status_bar=SessionStatusBar(), console=console, workspace=tmp_path, home=tmp_path / "home")


def _rows(session: AgentSession) -> dict[str, tuple[bool, str]]:
    return {name: (ok, detail) for name, ok, detail in _model_checks(session)}


def test_free_mode_lists_each_role_chain(session: AgentSession) -> None:
    session.model_policy.configure(billing="free", roles=ModelRoles())
    rows = _rows(session)
    assert rows["Modelos (billing)"][1].startswith("free")
    ok, detail = rows["Mordomo (memory)"]
    assert ok and "google/gemma-4-31b-it:free (ok)" in detail and "hoje US$ 0,000" in detail
    assert rows["Classificador"][0] and rows["Subagents (balanced)"][0]
    assert not rows["Catálogo OpenRouter"][0]  # sem cópia local
    assert "sem cópia local" in rows["Catálogo OpenRouter"][1]


def test_cooldown_gone_paid_and_last_error_are_visible(session: AgentSession, tmp_path: Path) -> None:
    path = tmp_path / "c.json"
    shutil.copy(FIXTURE, path)
    session.model_policy.catalog = ModelCatalog(path, clock=lambda: datetime(2026, 11, 21, tzinfo=UTC))
    session.model_policy.configure(
        billing="free", roles=ModelRoles(classifier=["nvidia/nemotron-3.5-lightning:free", "anthropic/claude-haiku-5.5"])
    )
    session.model_policy.report_failure("classifier", "nvidia/nemotron-3.5-lightning:free", RateLimitError("429"))
    rows = _rows(session)
    ok, detail = rows["Classificador"]
    assert not ok  # nada utilizável agora: o Senhor vê por quê
    assert "lightning:free (pausa até" in detail and "claude-haiku-5.5 (pago em modo free)" in detail
    assert "último erro" in detail and "429" in detail
    assert rows["Catálogo OpenRouter"][0] and "modelos · atualizado há" in rows["Catálogo OpenRouter"][1]


async def test_doctor_command_prints_the_section(session: AgentSession) -> None:
    context = CommandContext(session=session, console=session.console, clear_screen=MagicMock())
    await CommandRegistry.discover().dispatch("/doctor", context)
    output = session.console.file.getvalue()  # type: ignore[attr-defined]
    assert "Modelos (billing)" in output and "Mordomo (memory)" in output and "Catálogo OpenRouter" in output
