"""v0.5.4 Sprint 2.1 — tools pesadas fora do event loop, HOME explícito podado, Telegram nunca calado."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from typing import Any, ClassVar

import pytest

from orion.daemon.service import render_unit
from orion.governance.audit import AuditLogger
from orion.governance.pep import PolicyEnforcementPoint
from orion.governance.permissions import WorkspaceScope
from orion.runtime.local_provider import LocalRuntimeProvider
from orion.runtime.provider import RuntimeResult
from orion.runtime.tools.base import BaseTool
from orion.runtime.tools.glob import GlobTool
from orion.runtime.tools.grep import GrepTool
from orion.runtime.tools.read_file import ReadFileTool
from orion.runtime.tools.search_files import SearchFilesTool
from orion.runtime.tools.walk import home_root
from tests.unit import test_daemon as _base
from tests.unit.test_daemon_s2 import _components, _tg_daemon

# Fixtures do daemon (reexportadas para o pytest achá-las aqui).
daemon_env = _base.daemon_env
sockdir = _base.sockdir


def _runtime(tmp_path: Path) -> LocalRuntimeProvider:
    scope = WorkspaceScope([tmp_path])
    pep = PolicyEnforcementPoint(scope=scope, audit_logger=AuditLogger(tmp_path / "audit.log"))
    return LocalRuntimeProvider(pep=pep, scope=scope)


class _Blocking(BaseTool):
    name: ClassVar[str] = "blocking"
    offload: ClassVar[bool] = True
    thread: ClassVar[int | None] = None

    async def run(self, **params: Any) -> RuntimeResult:
        type(self).thread = threading.get_ident()
        time.sleep(0.3)  # I/O síncrono, como a caminhada do glob
        return RuntimeResult.ok("pronto")


class TestOffload:
    def test_heavy_tools_are_marked(self) -> None:
        for tool in (GlobTool, GrepTool, SearchFilesTool, ReadFileTool):
            assert tool.offload is True, tool.name
        assert BaseTool.offload is False

    async def test_offloaded_tool_does_not_block_the_loop(self, tmp_path: Path) -> None:
        runtime = _runtime(tmp_path)
        runtime._tools["blocking"] = _Blocking()  # noqa: SLF001
        ticks = 0

        async def ticker() -> None:
            nonlocal ticks
            while True:
                await asyncio.sleep(0.02)
                ticks += 1

        task = asyncio.create_task(ticker())
        result = await runtime.execute_direct("blocking", {})
        task.cancel()
        assert result.success and result.output == "pronto"
        assert ticks >= 5  # o loop seguiu vivo durante os 0,3 s
        assert _Blocking.thread != threading.get_ident()

    async def test_offloaded_failure_is_a_result(self, tmp_path: Path) -> None:
        class _Boom(_Blocking):
            async def run(self, **params: Any) -> RuntimeResult:
                raise RuntimeError("disco sumiu")

        runtime = _runtime(tmp_path)
        runtime._tools["boom"] = _Boom()  # noqa: SLF001
        with pytest.raises(RuntimeError, match="disco sumiu"):
            await runtime.execute_direct("boom", {})


class TestHomeAsExplicitPath:
    def test_home_and_ancestors_count_as_home(self) -> None:
        home = Path.home()
        assert home_root(str(home)) == (home, True)
        assert home_root(str(home) + "/") == (home, True)
        assert home_root("~") == (home, True)
        assert home_root(str(home.parent))[1] is True
        assert home_root("/")[1] is True
        project = home / "proj"
        assert home_root(str(project)) == (project, False)

    async def test_glob_with_home_path_is_pruned(self) -> None:
        home = Path.home()
        (home / "node_modules" / "x").mkdir(parents=True)
        (home / "node_modules" / "x" / "a.py").write_text("")
        (home / "proj").mkdir()
        (home / "proj" / "a.py").write_text("")
        (home / ".config" / "app").mkdir(parents=True)
        (home / ".config" / "app" / "c.toml").write_text("")
        result = await GlobTool().run(pattern="**/*.py", path=str(home))
        assert result.success
        assert "proj/a.py" in result.output and "node_modules" not in result.output
        hidden = await GlobTool().run(pattern="**/.config/**/*.toml", path=str(home))
        assert "c.toml" in hidden.output

    async def test_glob_in_project_unchanged(self) -> None:
        root = Path.home() / "proj"
        (root / "pkg").mkdir(parents=True)
        (root / "pkg" / "m.py").write_text("")
        (root / ".github").mkdir()
        (root / ".github" / "w.py").write_text("")
        result = await GlobTool().run(pattern="**/*.py", path=str(root))
        assert "pkg/m.py" in result.output


class TestTelegramNeverSilent:
    async def test_failed_turn_still_answers(self, daemon_env: dict[str, Any]) -> None:
        daemon, bot, _tg = _tg_daemon(daemon_env)
        _components(daemon)
        session = await daemon.telegram_session()

        async def run_turn(text: str) -> str:
            raise RuntimeError("explodiu")

        session.run_turn = run_turn  # type: ignore[method-assign]
        await daemon._telegram_prompt("faz algo")  # noqa: SLF001
        assert bot.sent() and bot.sent()[-1].startswith("Não consegui concluir")
        await daemon.close()

    async def test_busy_ack_and_typing(self, daemon_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
        from orion.daemon import app as app_module

        monkeypatch.setattr(app_module, "TELEGRAM_TYPING_EVERY_S", 0.05)
        daemon, bot, _tg = _tg_daemon(daemon_env)
        _components(daemon)
        session = await daemon.telegram_session()
        release = asyncio.Event()

        async def run_turn(text: str) -> str:
            if text == "primeiro":
                await release.wait()
            return f"feito: {text}"

        session.run_turn = run_turn  # type: ignore[method-assign]
        first = asyncio.create_task(daemon._telegram_prompt("primeiro"))  # noqa: SLF001
        await asyncio.sleep(0.2)
        second = asyncio.create_task(daemon._telegram_prompt("segundo"))  # noqa: SLF001
        await asyncio.sleep(0.05)
        assert any(t.startswith("Ainda estou no pedido anterior") for t in bot.sent())
        assert "sendChatAction" in [m for m, _ in bot.requests]
        release.set()
        await asyncio.gather(first, second)
        assert bot.sent()[-2:] == ["feito: primeiro", "feito: segundo"]
        await daemon.close()


def test_unit_memory_high_default_is_1g() -> None:
    assert "MemoryHigh=1G" in render_unit(["/bin/orion", "daemon", "run"])


async def test_enable_refreshes_a_stale_unit(tmp_path: Path) -> None:
    """Unit de versão anterior (MemoryHigh=512M) é regravada no enable; a atual não é tocada."""
    from tests.unit.test_daemon_system import FakeRunner, mgr

    r = FakeRunner()
    m = mgr(tmp_path, r)
    await m.install()
    m.unit_path.write_text(m.unit_path.read_text().replace("MemoryHigh=1G", "MemoryHigh=512M"))
    r.calls.clear()
    await m.enable()
    assert "MemoryHigh=1G" in m.unit_path.read_text()
    assert ["systemctl", "--user", "daemon-reload"] in r.calls
    r.calls.clear()
    await m.enable()
    assert ["systemctl", "--user", "daemon-reload"] not in r.calls
