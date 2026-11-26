"""v0.5.4 Sprint 2: systemd com ambiente gráfico, schedule_create(mission=...), /doctor com cota."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from orion.daemon.missions import MissionStore
from orion.daemon.service import CommandResult
from orion.governance.pause import PauseSwitch
from orion.governance.pep import AutonomyMode
from orion.runtime.tools.schedule import ScheduleCreateTool
from orion.scheduler.store import ScheduleStore
from tests.unit.test_daemon_system import FakeRunner, mgr


class EnvRunner(FakeRunner):
    def __init__(self, env: str = "", rc: int = 0) -> None:
        super().__init__()
        self.env = env
        self.rc = rc

    async def run(self, argv: list[str]) -> CommandResult:
        self.calls.append(argv)
        if "show-environment" in argv:
            return CommandResult(returncode=self.rc, stdout=self.env)
        return CommandResult(returncode=0)


async def test_enable_imports_graphic_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus")
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    runner = FakeRunner()
    await mgr(tmp_path, runner).enable()
    imported = next(c for c in runner.calls if "import-environment" in c)
    assert imported[-3:] == ["WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR"]
    assert "DISPLAY" not in imported  # ausente na sessão: não importa vazio


async def test_missing_graphic_env(tmp_path: Path) -> None:
    full = EnvRunner("DISPLAY=:0\nDBUS_SESSION_BUS_ADDRESS=x\nXDG_RUNTIME_DIR=/run/user/1000\n")
    assert await mgr(tmp_path, full).missing_graphic_env() == []
    bare = EnvRunner("HOME=/home/u\n")
    assert await mgr(tmp_path, bare).missing_graphic_env() == [
        "DISPLAY/WAYLAND_DISPLAY",
        "DBUS_SESSION_BUS_ADDRESS",
        "XDG_RUNTIME_DIR",
    ]
    assert len(await mgr(tmp_path, EnvRunner(rc=1)).missing_graphic_env()) == 4


def _tool(tmp_path: Path, mode: AutonomyMode = AutonomyMode.WORKSPACE_AUTO) -> ScheduleCreateTool:
    return ScheduleCreateTool(
        tmp_path / "home",
        workspace=tmp_path,
        autonomy=lambda: mode,
        trusted=lambda: True,
        daemon_enabled=lambda: True,
        socket=tmp_path / "none.sock",
    )


async def test_schedule_create_with_mission(tmp_path: Path) -> None:
    result = await _tool(tmp_path).run(
        spec="0 7 * * 1-5",
        agent="explore",
        mission={
            "name": "Radar",
            "goal": "prospectar",
            "steps": ["buscar", "", "pontuar"],
            "window_start": "07:00",
            "window_end": "11:00",
            "request_budget": 300,
            "mode": "full",
        },
    )
    assert result.success, result.error
    store = ScheduleStore(tmp_path / "home" / "schedules.db")
    sch = store.list()[0]
    store.close()
    missions = MissionStore(tmp_path / "home" / "missions.db")
    m = missions.mission(sch.mission_id or "")
    missions.close()
    assert m is not None and m.steps == ["buscar", "pontuar"] and m.mode == "auto"  # nunca acima da sessão
    assert m.agent == "explore" and sch.agent == "explore" and sch.prompt == "prospectar"


async def test_schedule_create_mission_errors(tmp_path: Path) -> None:
    tool = _tool(tmp_path)
    assert not (await tool.run(spec="0 7 * * *", mission={"goal": "  "})).success
    assert not (await tool.run(spec="0 7 * * *", mission={"goal": "x", "window_start": "7h"})).success


def test_pause_switch(tmp_path: Path) -> None:
    switch = PauseSwitch(tmp_path)
    assert not switch.is_paused() and not switch.resume() and switch.info() == {}
    switch.pause("telegram", "teste")
    assert switch.is_paused() and switch.info()["by"] == "telegram"
    assert oct((tmp_path / "paused").stat().st_mode & 0o777) == "0o600"
    assert switch.resume() and not switch.is_paused()


async def test_doctor_shows_quota(tmp_path: Path) -> None:
    from orion.gateway.quota import RequestQuota
    from orion.tui.commands.operation import _daemon_env_checks, _quota_checks

    class S:
        home = tmp_path
        quota = RequestQuota(tmp_path / "quota.db")

    rows = _quota_checks(S())
    assert rows[0][0] == "Cota (OpenRouter free)" and "0/1000" in rows[0][2]
    assert any(name == "Teto diário" and not ok for name, ok, _ in rows)

    class Broken:
        class quota:  # noqa: N801
            @staticmethod
            def snapshot() -> Any:
                raise RuntimeError("x")

    assert _quota_checks(Broken())[0][1] is False
    assert _quota_checks(type("N", (), {"quota": None})()) == []
    assert await _daemon_env_checks(S()) == []  # sem unit instalada: nada a dizer


async def test_doctor_daemon_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from orion.tui.commands import operation

    class FakeManager:
        def __init__(self, home: Path) -> None:
            self.unit_path = tmp_path / "unit"
            self.unit_path.write_text("x")

        async def missing_graphic_env(self) -> list[str]:
            return ["XDG_RUNTIME_DIR"]

    monkeypatch.setattr("orion.daemon.service.ServiceManager", FakeManager)
    rows = await operation._daemon_env_checks(type("S", (), {"home": tmp_path})())
    assert rows[0][1] is False and "XDG_RUNTIME_DIR" in rows[0][2]
