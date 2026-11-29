"""v0.5.4 Sprint 1 — tools de desktop e ``run_command`` com app gráfico (CA-04)."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from orion.governance.desktop_entries import application_dirs, find_desktop_entry
from orion.runtime.tools.desktop import (
    ClipboardReadTool,
    ClipboardWriteTool,
    LaunchAppTool,
    OpenUrlTool,
    ScreenshotTool,
    desktop_tools,
    redact_secrets,
)
from orion.runtime.tools.run_command import RunCommandTool, gui_program

WAYLAND = {"WAYLAND_DISPLAY": "wayland-0", "PATH": "/usr/bin:/bin"}


def write_entry(folder: Path, desktop_id: str, body: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{desktop_id}.desktop"
    path.write_text("[Desktop Entry]\nType=Application\n" + body)
    return path


class TestDesktopEntries:
    def test_find_by_id_name_and_exec(self, tmp_path: Path) -> None:
        apps = tmp_path / "applications"
        write_entry(apps, "org.gnome.Calculator", "Name=Calculadora\nExec=gnome-calculator %U\n")
        write_entry(apps, "code", "Name=Visual Studio Code\nExec=/usr/share/code/code --unity-launch %F\n")
        write_entry(apps, "hidden", "Name=Oculto\nExec=x\nHidden=true\n")
        dirs = [apps]
        calc = find_desktop_entry("org.gnome.Calculator", dirs)
        assert calc is not None and calc.exec_argv == ("gnome-calculator",)
        assert find_desktop_entry("calculadora", dirs) == calc
        assert find_desktop_entry("Calculator", dirs) == calc  # sufixo do id
        code = find_desktop_entry("code", dirs)
        assert code is not None and code.exec_argv == ("/usr/share/code/code", "--unity-launch")
        assert find_desktop_entry("Oculto", dirs) is None
        assert find_desktop_entry("../etc/passwd", dirs) is None
        assert find_desktop_entry("", dirs) is None

    def test_xdg_dirs(self, tmp_path: Path) -> None:
        dirs = application_dirs(tmp_path, {"XDG_DATA_DIRS": "/a:/b"})
        assert dirs[0] == tmp_path / ".local/share/applications"
        assert Path("/a/applications") in dirs and Path("/var/lib/flatpak/exports/share/applications") in dirs


class FakeProc:
    def __init__(self, code: int | None = None) -> None:
        self.pid = 4242
        self._code = code

    def poll(self) -> int | None:
        return self._code

    def wait(self) -> int:
        return self._code or 0


class TestLaunchApp:
    async def test_installed_app_returns_pid_fast(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        apps = tmp_path / "apps"
        write_entry(apps, "org.gnome.Calculator", "Name=Calculadora\nExec=gnome-calculator %U\n")
        spawned: list[list[str]] = []

        def spawn(argv: list[str], **kw: Any) -> FakeProc:
            spawned.append(argv)
            assert kw["start_new_session"] is True and kw["stdin"] == subprocess.DEVNULL
            return FakeProc()

        tool = LaunchAppTool(tmp_path / "logs", env=WAYLAND, finder=lambda n: find_desktop_entry(n, [apps]), spawn=spawn)
        started = time.monotonic()
        result = await tool.run(name="Calculadora", args=["--mode=advanced"])
        assert time.monotonic() - started < 2
        assert result.success and result.metadata["pid"] == 4242
        assert spawned == [["gnome-calculator", "--mode=advanced"]]
        assert Path(result.metadata["log"]).parent == tmp_path / "logs"

    async def test_real_detached_process_keeps_running(self, tmp_path: Path) -> None:
        bindir = tmp_path / "bin"
        bindir.mkdir()
        script = bindir / "fake-app"
        script.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(30)\n")
        script.chmod(0o755)
        tool = LaunchAppTool(tmp_path / "logs", env={"DISPLAY": ":0", "PATH": str(bindir)}, finder=lambda n: None)
        result = await tool.run(name="fake-app")
        assert result.success
        pid = int(result.metadata["pid"])
        try:
            Path(f"/proc/{pid}").stat()  # vivo depois do retorno
        finally:
            import os
            import signal

            os.kill(pid, signal.SIGTERM)

    async def test_app_that_dies_reports_log(self, tmp_path: Path) -> None:
        def spawn(argv: list[str], **kw: Any) -> FakeProc:
            kw["stdout"].write(b"erro: sem display\n")
            return FakeProc(code=1)

        tool = LaunchAppTool(tmp_path / "logs", env=WAYLAND, finder=lambda n: None, spawn=spawn)
        tool._env = {**WAYLAND, "PATH": str(Path(sys.executable).parent)}
        result = await tool.run(name=Path(sys.executable).name)
        assert not result.success and "sem display" in (result.error or result.output)

    async def test_terminal_app_and_unknown(self, tmp_path: Path) -> None:
        apps = tmp_path / "apps"
        write_entry(apps, "htop", "Name=htop\nExec=htop\nTerminal=true\n")
        tool = LaunchAppTool(tmp_path / "logs", env=WAYLAND, finder=lambda n: find_desktop_entry(n, [apps]))
        assert "terminal app" in ((await tool.run(name="htop")).error or "")
        assert "no installed app" in ((await tool.run(name="nao-existe-xyz")).error or "")
        assert "name" in ((await tool.run()).error or "")

    async def test_no_display(self, tmp_path: Path) -> None:
        result = await LaunchAppTool(tmp_path, env={}).run(name="x")
        assert not result.success and "no graphical session" in (result.error or "")


class TestOpenUrl:
    async def test_http_goes_through_policy_and_opens(self, tmp_path: Path) -> None:
        spawned: list[list[str]] = []

        class Policy:
            def check(self, url: str) -> str:
                if "bloqueado" in url:
                    from orion.runtime.tools.web_policy import WebPolicyError

                    raise WebPolicyError("domain blocked by the Senhor")
                return url

        bindir = tmp_path / "bin"
        bindir.mkdir()
        (bindir / "xdg-open").write_text("#!/bin/sh\n")
        (bindir / "xdg-open").chmod(0o755)
        tool = OpenUrlTool(env={"DISPLAY": ":0", "PATH": str(bindir)}, policy=Policy(), spawn=lambda argv, **kw: spawned.append(argv) or FakeProc())
        assert (await tool.run(url="https://example.com")).success
        assert spawned[0][1] == "https://example.com"
        assert "blocked" in ((await tool.run(url="https://bloqueado.io")).error or "")
        assert "only http" in ((await tool.run(url="ftp://x")).error or "")
        assert "not found" in ((await tool.run(url="file:///nao/existe.pdf")).error or "")


class TestScreenshot:
    async def test_capture_attached_when_model_has_vision(self, tmp_path: Path) -> None:
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 64

        async def capture(target: Path, region: str) -> bool:
            target.write_bytes(png)
            return True

        tool = ScreenshotTool(tmp_path / "screens", env=WAYLAND, capture=capture)
        result = await tool.run()
        assert result.success and result.metadata["attached"] is True
        assert result.metadata["image"]["media_type"] == "image/png"
        assert Path(result.metadata["path"]).parent == tmp_path / "screens"

    async def test_without_vision_says_so(self, tmp_path: Path) -> None:
        async def capture(target: Path, region: str) -> bool:
            target.write_bytes(b"\x89PNG")
            return True

        result = await ScreenshotTool(tmp_path, env=WAYLAND, vision=lambda: False, capture=capture).run()
        assert result.success and "no vision" in result.output and "image" not in result.metadata

    async def test_failed_capture(self, tmp_path: Path) -> None:
        async def capture(target: Path, region: str) -> bool:
            return False

        result = await ScreenshotTool(tmp_path, env=WAYLAND, capture=capture).run()
        assert not result.success and "no capture" in (result.error or "")

    def test_old_captures_are_pruned(self, tmp_path: Path) -> None:
        import os

        old = tmp_path / "old.png"
        old.write_bytes(b"x")
        os.utime(old, (time.time() - 8 * 86400,) * 2)
        new = tmp_path / "new.png"
        new.write_bytes(b"x")
        assert ScreenshotTool(tmp_path).prune() == 1
        assert new.exists() and not old.exists()


class TestClipboard:
    def test_redaction(self) -> None:
        text, n = redact_secrets("chave sk-or-v1-abcdefghijklmnopqrstuvwxyz0123 e senha=hunter2 e ghp_" + "a" * 30)
        assert n == 3 and "hunter2" not in text and "sk-or-v1" not in text and "[redigido]" in text

    async def test_read_redacts_and_write_copies(self, tmp_path: Path) -> None:
        bindir = tmp_path / "bin"
        bindir.mkdir()
        store = tmp_path / "clip.txt"
        store.write_text("token=abc123 e texto")
        (bindir / "wl-paste").write_text(f"#!/bin/sh\ncat {store}\n")
        (bindir / "wl-copy").write_text(f"#!/bin/sh\ncat > {store}\n")
        for name in ("wl-paste", "wl-copy"):
            (bindir / name).chmod(0o755)
        env = {"WAYLAND_DISPLAY": "w", "PATH": f"{bindir}:/usr/bin:/bin"}
        read = await ClipboardReadTool(env).run()
        assert read.success and "abc123" not in read.output and read.metadata["redacted"] == 1
        wrote = await ClipboardWriteTool(env).run(text="olá Senhor")
        assert wrote.success and store.read_text() == "olá Senhor"

    async def test_missing_tools(self, tmp_path: Path) -> None:
        env = {"WAYLAND_DISPLAY": "w", "PATH": str(tmp_path)}
        assert "install" in ((await ClipboardReadTool(env).run()).error or "")
        assert "install" in ((await ClipboardWriteTool(env).run(text="x")).error or "")


class TestRunCommandGui:
    @pytest.mark.parametrize("command", ["code .", "nautilus ~/Downloads", "brave-browser https://x.io", "FOO=1 firefox"])
    def test_gui_programs_detected(self, command: str) -> None:
        assert gui_program(command) is not None

    @pytest.mark.parametrize("command", ["code --version", "code . &", "ls | code -", "python3 -m code", "echo code"])
    def test_not_gui(self, command: str) -> None:
        assert gui_program(command) is None

    async def test_refused_with_hint(self) -> None:
        result = await RunCommandTool().run(command="code .")
        assert not result.success and "launch_app" in (result.error or "")

    def test_description_has_no_approval_claim(self) -> None:
        assert "Requires user approval" not in RunCommandTool.description


def test_factory_builds_five_tools(tmp_path: Path) -> None:
    names = [t.name for t in desktop_tools(tmp_path)]
    assert names == ["launch_app", "open_url", "screenshot", "clipboard_read", "clipboard_write"]
