"""v0.5.4 Sprint 1 — busca a partir do HOME (CA-01), modo persistente (CA-03), Brave com teto (CA-07)
e HOME isolado nos testes (CA-06)."""

from __future__ import annotations

import io
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from rich.console import Console

from orion.runtime.search import SearchChain
from orion.runtime.search.providers import BraveSearch, DdgsSearch, MonthlyCounter
from orion.runtime.tools.glob import GlobTool
from orion.runtime.tools.grep import GrepTool
from orion.runtime.tools.search_files import SearchFilesTool
from orion.runtime.tools.walk import Walk, matches_glob
from orion.runtime.tools.web_search import WebSearchTool


@pytest.fixture()
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    root = tmp_path / "home"
    (root / "Documentos" / "reunioes").mkdir(parents=True)
    (root / "Documentos" / "reunioes" / "notas-reuniao.md").write_text("pauta: TalkCode\n")
    (root / "projeto" / "node_modules" / "lib").mkdir(parents=True)
    (root / "projeto" / "node_modules" / "lib" / "notas-reuniao.md").write_text("pauta: lixo\n")
    (root / ".cache" / "x").mkdir(parents=True)
    (root / ".cache" / "x" / "notas-reuniao.md").write_text("pauta: cache\n")
    (root / ".local" / "share" / "Trash" / "files").mkdir(parents=True)
    (root / ".local" / "share" / "Trash" / "files" / "notas-reuniao.md").write_text("pauta: lixeira\n")
    monkeypatch.setenv("HOME", str(root))
    monkeypatch.chdir(tmp_path)
    return root


class TestSearchFromHome:  # CA-01
    async def test_glob_without_path_finds_in_home_and_prunes(self, home: Path) -> None:
        result = await GlobTool().run(pattern="**/notas-reuniao.md")
        assert result.success
        assert result.output.strip() == str(home / "Documentos" / "reunioes" / "notas-reuniao.md")

    async def test_search_files_without_path(self, home: Path) -> None:
        found = await SearchFilesTool().run(pattern="notas-reuniao.md")
        assert found.output.strip() == str(home / "Documentos" / "reunioes" / "notas-reuniao.md")
        grep = await SearchFilesTool().run(mode="grep", pattern="pauta")
        assert "TalkCode" in grep.output and "lixo" not in grep.output and "lixeira" not in grep.output

    async def test_grep_without_path(self, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        import shutil

        for use_rg in (False, True):
            if use_rg and shutil.which("rg") is None:
                continue
            with monkeypatch.context() as patch:
                if not use_rg:
                    patch.setattr("orion.runtime.tools.grep.shutil.which", lambda _n: None)
                result = await GrepTool().run(pattern="pauta", output_mode="content")
            assert result.metadata["engine"] == ("ripgrep" if use_rg else "python")
            assert "TalkCode" in result.output, use_rg
            assert "lixo" not in result.output and "cache" not in result.output and "lixeira" not in result.output

    async def test_explicit_path_keeps_old_semantics(self, home: Path) -> None:
        result = await GlobTool().run(pattern="*.md", path=str(home / "Documentos"))
        assert result.output == "(no matches)"  # "*.md" sem ** é só o topo da pasta

    def test_walk_cap(self, home: Path) -> None:
        for i in range(30):
            (home / f"f{i}.txt").write_text("x")
        walk = Walk(home, max_visited=10)
        assert len(list(walk)) == 10 and walk.capped

    def test_matches_glob(self) -> None:
        assert matches_glob("a/b/notas.md", "*.md")
        assert matches_glob("a/b/notas.md", "**/notas.md")
        assert matches_glob("src/x/test_a.py", "src/**/test_*.py")
        assert not matches_glob("a/b/notas.txt", "*.md")


class TestModePersistence:  # CA-03
    def make(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
        from orion.tui.session import AgentSession
        from orion.tui.status_bar import SessionStatusBar
        from orion.tui.theme import get_orion_theme

        monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
        return AgentSession(
            status_bar=SessionStatusBar(),
            console=Console(file=io.StringIO(), theme=get_orion_theme()),
            workspace=tmp_path,
            home=tmp_path / "orion",
        )

    async def test_mode_command_and_cycle_persist(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from orion.tui.commands.base import CommandContext
        from orion.tui.commands.mode import ModeCommand
        from orion.tui.session import AgentMode

        session = self.make(tmp_path, monkeypatch)
        ctx = CommandContext(session=session, console=session.console, clear_screen=lambda: None)
        shown = await ModeCommand().execute("", ctx)
        assert "Modo atual: auto" in shown.output_message
        assert (await ModeCommand().execute("full", ctx)).success
        assert not (await ModeCommand().execute("turbo", ctx)).success
        settings = json.loads((tmp_path / "orion" / "settings.json").read_text())
        assert settings["mode"] == "full"
        session.shutdown()
        again = self.make(tmp_path, monkeypatch)
        assert again.mode == AgentMode.FULL  # sobrevive ao reinício
        again.cycle_mode()  # full -> plan (Shift+Tab)
        assert json.loads((tmp_path / "orion" / "settings.json").read_text())["mode"] == "plan"
        again.shutdown()

    async def test_goal_never_downgrades_full(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from orion.tui.commands.base import CommandContext
        from orion.tui.commands.cognitive import GoalCommand
        from orion.tui.session import AgentMode

        session = self.make(tmp_path, monkeypatch)
        turns: list[str] = []

        async def fake_turn(text: str) -> None:
            turns.append(text)

        session.run_turn = fake_turn
        ctx = CommandContext(session=session, console=session.console, clear_screen=lambda: None)
        session.set_mode(AgentMode.FULL)
        await GoalCommand().execute("publicar", ctx)
        assert session.mode == AgentMode.FULL
        session.set_mode(AgentMode.ASK)
        await GoalCommand().execute("publicar", ctx)
        assert session.mode == AgentMode.AUTO
        assert len(turns) == 2
        assert not (tmp_path / "orion" / "settings.json").exists() or "mode" not in json.loads(
            (tmp_path / "orion" / "settings.json").read_text()
        )  # /goal e tools não gravam
        session.shutdown()

    def test_session_environment_and_turns(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        session = self.make(tmp_path, monkeypatch)
        assert session.max_turns == 40
        assert f"cwd: {tmp_path.resolve()}" in session.environment.stable_block()
        assert "modo auto" in session.environment.volatile_line()
        assert session.runtime.get_tool("launch_app") is not None
        session.shutdown()


class TestBraveCap:  # CA-07
    def test_counter_persists_and_rolls_over(self, tmp_path: Path) -> None:
        now = {"t": datetime(2026, 11, 30, tzinfo=UTC)}
        counter = MonthlyCounter(tmp_path, cap=2, clock=lambda: now["t"])
        assert counter.add() == 1 and counter.add() == 2 and counter.exhausted()
        assert MonthlyCounter(tmp_path, cap=2, clock=lambda: now["t"]).used() == 2  # reinício
        assert oct(os.stat(tmp_path / "search_usage.json").st_mode)[-3:] == "600"
        now["t"] = datetime(2026, 12, 1, tzinfo=UTC)
        assert counter.used() == 0 and not counter.exhausted()

    async def test_over_cap_or_402_falls_to_ddgs_and_says_so(self, tmp_path: Path) -> None:
        class FakeDdgs:
            def text(self, query: str, max_results: int) -> list[dict[str, str]]:
                return [{"title": "R", "href": "https://r.io", "body": "ok"}]

        ok = httpx.MockTransport(lambda r: httpx.Response(200, json={"web": {"results": [{"title": "B", "url": "https://b.io"}]}}))
        counter = MonthlyCounter(tmp_path, cap=1)
        chain = SearchChain([BraveSearch("k", transport=ok, counter=counter), DdgsSearch(factory=FakeDdgs)])
        first = await chain.search("x", 5)
        assert first.provider == "brave" and counter.used() == 1
        second = await chain.search("x", 5)
        assert second.provider == "ddgs" and "teto mensal" in second.describe_attempts()
        no_credit = httpx.MockTransport(lambda r: httpx.Response(402))
        third = await SearchChain([BraveSearch("k", transport=no_credit), DdgsSearch(factory=FakeDdgs)]).search("x", 5)
        assert third.provider == "ddgs" and "402" in third.describe_attempts()

    async def test_tool_reports_provider_and_uses_cap(self, tmp_path: Path) -> None:
        ok = httpx.MockTransport(lambda r: httpx.Response(200, json={"web": {"results": [{"title": "B", "url": "https://b.io"}]}}))
        tool = WebSearchTool(transport=ok, home=tmp_path, env_reader=lambda: {"BRAVE_API_KEY": "k"})
        tool.configure(order=["brave"], brave_monthly_cap=5, home=tmp_path)
        result = await tool.run(query="python")
        assert result.success and result.metadata["provider"] == "brave" and "via brave" in result.output
        # Sprint 2 (ADR-056): a contagem mensal mora na RequestQuota; o JSON antigo é migrado uma vez.
        from orion.gateway.quota import RequestQuota

        assert RequestQuota(tmp_path / "quota.db").count_month("brave") == 1

    async def test_tool_migrates_legacy_json_once(self, tmp_path: Path) -> None:
        from datetime import UTC, datetime

        from orion.gateway.quota import RequestQuota

        month = datetime.now(UTC).strftime("%Y-%m")
        (tmp_path / "search_usage.json").write_text(json.dumps({"month": month, "brave": 5}))
        ok = httpx.MockTransport(lambda r: httpx.Response(200, json={"web": {"results": [{"title": "B", "url": "https://b.io"}]}}))
        tool = WebSearchTool(transport=ok, home=tmp_path, env_reader=lambda: {"BRAVE_API_KEY": "k"})
        tool.configure(order=["brave", "ddgs"], brave_monthly_cap=6, home=tmp_path)
        assert (await tool.run(query="a")).metadata["provider"] == "brave"
        assert RequestQuota(tmp_path / "quota.db").count_month("brave") == 6


class TestIsolation:  # CA-06
    def test_home_is_never_the_real_one(self) -> None:
        from tests.conftest import _REAL_HOME

        assert Path(os.path.expanduser("~")) != _REAL_HOME
        assert Path.home() != _REAL_HOME
        assert "DISPLAY" not in os.environ and "WAYLAND_DISPLAY" not in os.environ

    def test_default_audit_path_follows_home(self) -> None:
        from orion.governance.audit import AuditLogger

        assert AuditLogger()._path == Path.home() / ".orion" / "audit.log"
