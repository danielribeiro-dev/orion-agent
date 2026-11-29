"""
O.R.I.O.N — Tools de desktop (v0.5.4 Sprint 1, ADR-054)

* ``launch_app``: abre um app instalado (entrada ``.desktop``) ou um binário, desanexado
  (sessão própria, saída em ``~/.orion/logs/apps/``), e devolve o PID em menos de 2 s, sem
  timeout. Livre para app instalado; Classificada para binário solto.
* ``open_url``: abre http(s) no navegador padrão (política da web, ADR-049) ou um arquivo do
  Senhor no app padrão (``xdg-open`` desanexado).
* ``screenshot``: portal ``org.freedesktop.portal.Screenshot`` (GNOME/Wayland), com reserva no
  ``gnome-screenshot``; PNG em ``~/.orion/cache/screens/`` (7 dias). A imagem vai só ao modelo
  da sessão, e só quando ele tem visão.
* ``clipboard_read`` / ``clipboard_write``: ``wl-paste``/``wl-copy`` no Wayland, ``xclip`` no X11.
  A leitura redige padrões de chave antes de devolver.

Faixas em ``governance/bands.py`` (``TOOL_BANDS`` e ``_desktop_tool_verdict``).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from orion.governance.desktop_entries import DesktopEntry, find_desktop_entry
from orion.runtime.provider import RuntimeResult
from orion.runtime.tools.base import BaseTool
from orion.runtime.tools.read_file import MAX_IMAGE_BYTES, encode_image

#: Quanto esperar para ver se o app morreu na partida (o PID volta em menos de 2 s).
_STARTUP_GRACE_S = 0.4
SCREEN_RETENTION_DAYS = 7
_SCREENSHOT_TIMEOUT_S = 20.0
_CLIPBOARD_TIMEOUT_S = 5.0
_CLIPBOARD_MAX_CHARS = 20_000

#: Padrões de segredo redigidos do clipboard antes de irem ao modelo.
_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"sk-ant-[A-Za-z0-9_-]{16,}"),
    re.compile(r"sk-or-v1-[A-Za-z0-9]{16,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"AIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b"),  # token de bot do Telegram
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(password|passwd|senha|secret|token|api[_-]?key)\s*[:=]\s*\S+"),
)

Env = Mapping[str, str]


def redact_secrets(text: str) -> tuple[str, int]:
    """Texto com padrões de chave trocados por ``[redigido]`` e quantos foram trocados."""
    count = 0
    for pattern in _SECRET_PATTERNS:
        text, n = pattern.subn("[redigido]", text)
        count += n
    return text, count


def _graphical(env: Env) -> bool:
    return bool(env.get("WAYLAND_DISPLAY") or env.get("DISPLAY"))


def _no_display() -> RuntimeResult:
    return RuntimeResult.fail(
        "no graphical session (DISPLAY/WAYLAND_DISPLAY unset): this ORION cannot open windows, "
        "capture the screen or use the clipboard. Tell the Senhor instead of retrying."
    )


def _reap(proc: subprocess.Popen[bytes]) -> None:
    """Colhe o processo quando ele terminar (sem zumbi), sem prender o turno."""
    threading.Thread(target=proc.wait, name=f"orion-app-{proc.pid}", daemon=True).start()


class LaunchAppTool(BaseTool):
    name = "launch_app"
    description = (
        "Open a desktop application and return immediately with its PID (the app keeps running; "
        "no timeout). Pass 'name' (visible name like 'Calculadora', desktop id like "
        "'org.gnome.Calculator', or program like 'code'). Use this instead of run_command for "
        "anything that opens a window."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "App name, desktop id or program."},
            "desktop_id": {"type": "string", "description": "Exact desktop id (alternative to name)."},
            "args": {"type": "array", "items": {"type": "string"}, "description": "Extra arguments (files, URLs)."},
        },
    }

    def __init__(
        self,
        logs_dir: Path | None = None,
        env: Env | None = None,
        finder: Callable[[str], DesktopEntry | None] = find_desktop_entry,
        spawn: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
    ) -> None:
        self._logs_dir = logs_dir
        self._env = env
        self._finder = finder
        self._spawn = spawn

    @property
    def env(self) -> Env:
        return os.environ if self._env is None else self._env

    def _log_path(self, label: str) -> Path:
        base = self._logs_dir or Path.home() / ".orion" / "logs" / "apps"
        base.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", label)[:60] or "app"
        return base / f"{datetime.now():%Y%m%d-%H%M%S}-{safe}.log"

    async def run(
        self, name: str = "", desktop_id: str = "", args: Sequence[str] | None = None, **_: Any
    ) -> RuntimeResult:
        wanted = (desktop_id or name).strip()
        if not wanted:
            return RuntimeResult.fail("launch_app: pass 'name' or 'desktop_id'.")
        if not _graphical(self.env):
            return _no_display()
        extra = [str(a) for a in (args or [])]
        entry = self._finder(wanted)
        if entry is not None:
            argv = [*entry.exec_argv, *extra]
            label = entry.desktop_id
            if entry.terminal:
                return RuntimeResult.fail(
                    f"launch_app: '{entry.name}' is a terminal app; run it with run_command instead."
                )
        else:
            binary = shutil.which(wanted, path=self.env.get("PATH"))
            if binary is None:
                return RuntimeResult.fail(
                    f"launch_app: no installed app or program named '{wanted}'. Search installed apps "
                    "with glob on ~/.local/share/applications or /usr/share/applications."
                )
            argv = [binary, *extra]
            label = os.path.basename(binary)
        log_path = self._log_path(label)
        return await asyncio.to_thread(self._start, argv, label, log_path)

    def _start(self, argv: list[str], label: str, log_path: Path) -> RuntimeResult:
        try:
            with log_path.open("ab") as log:
                proc = self._spawn(
                    argv,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                    env=dict(self.env),
                    close_fds=True,
                )
        except OSError as exc:
            return RuntimeResult.fail(f"launch_app: could not start '{label}': {exc}")
        time.sleep(_STARTUP_GRACE_S)
        code = proc.poll()
        if code not in (None, 0):
            tail = _tail(log_path)
            return RuntimeResult.fail(
                f"launch_app: '{label}' exited right away with code {code}.\n{tail}", pid=proc.pid, exit_code=code
            )
        if code is None:
            _reap(proc)
        # Código 0 logo na partida é comum: lançadores (flatpak, gtk-launch, app de instância
        # única) entregam a janela a outro processo e saem.
        return RuntimeResult.ok(
            f"Started '{label}' (pid {proc.pid}); it keeps running detached. Log: {log_path}",
            pid=proc.pid,
            log=str(log_path),
            handed_off=code == 0,
        )


def _tail(path: Path, lines: int = 15) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


class OpenUrlTool(BaseTool):
    name = "open_url"
    description = (
        "Open an http(s) URL in the Senhor's default browser, or a file:// path in its default app. "
        "Returns immediately. To READ a page, use web_fetch instead."
    )
    input_schema = {
        "type": "object",
        "properties": {"url": {"type": "string", "description": "http(s):// or file:// URL."}},
        "required": ["url"],
    }

    def __init__(
        self,
        env: Env | None = None,
        policy: Any = None,
        spawn: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
    ) -> None:
        self._env = env
        self._policy = policy
        self._spawn = spawn

    @property
    def env(self) -> Env:
        return os.environ if self._env is None else self._env

    async def run(self, url: str, **_: Any) -> RuntimeResult:
        target = url.strip()
        if not target:
            return RuntimeResult.fail("open_url: 'url' must be non-empty.")
        if not _graphical(self.env):
            return _no_display()
        if target.startswith("file://"):
            if not Path(target.removeprefix("file://")).expanduser().exists():
                return RuntimeResult.fail(f"open_url: file not found: {target}")
        elif re.match(r"https?://", target):
            from orion.runtime.tools.web_policy import WebPolicy, WebPolicyError

            try:
                (self._policy or WebPolicy()).check(target)
            except WebPolicyError as exc:
                return RuntimeResult.fail(f"open_url: {exc}")
        else:
            return RuntimeResult.fail("open_url: only http(s):// and file:// URLs are supported.")
        opener = shutil.which("xdg-open", path=self.env.get("PATH")) or shutil.which("gio", path=self.env.get("PATH"))
        if opener is None:
            return RuntimeResult.fail("open_url: neither xdg-open nor gio is installed.")
        argv = [opener, target] if opener.endswith("xdg-open") else [opener, "open", target]
        try:
            proc = self._spawn(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=dict(self.env),
            )
        except OSError as exc:
            return RuntimeResult.fail(f"open_url: {exc}")
        _reap(proc)
        return RuntimeResult.ok(f"Opened {target}.", pid=proc.pid)


class ScreenshotTool(BaseTool):
    name = "screenshot"
    description = (
        "Capture the Senhor's screen and show it to you as an image (only when your model has "
        "vision). Use it to see what is open on the desktop. The image is never sent elsewhere."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "region": {
                "type": "string",
                "enum": ["screen", "window"],
                "description": "Whole screen (default) or the active window.",
            }
        },
    }
    read_only = True

    def __init__(
        self,
        cache_dir: Path | None = None,
        env: Env | None = None,
        vision: Callable[[], bool] = lambda: True,
        capture: Callable[[Path, str], Any] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._cache_dir = cache_dir
        self._env = env
        self._vision = vision
        self._capture = capture
        self._clock = clock

    @property
    def env(self) -> Env:
        return os.environ if self._env is None else self._env

    @property
    def cache_dir(self) -> Path:
        return self._cache_dir or Path.home() / ".orion" / "cache" / "screens"

    def prune(self) -> int:
        """Apaga capturas com mais de 7 dias; devolve quantas."""
        cutoff = self._clock() - SCREEN_RETENTION_DAYS * 86400
        removed = 0
        for old in self.cache_dir.glob("*.png"):
            with contextlib.suppress(OSError):
                if old.stat().st_mtime < cutoff:
                    old.unlink()
                    removed += 1
        return removed

    async def run(self, region: str = "screen", **_: Any) -> RuntimeResult:
        if not _graphical(self.env):
            return _no_display()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.prune()
        target = self.cache_dir / f"{datetime.now():%Y%m%d-%H%M%S}.png"
        capture = self._capture or self._default_capture
        try:
            ok = await capture(target, region)
        except Exception as exc:  # noqa: BLE001 - captura falha vira erro da tool
            return RuntimeResult.fail(f"screenshot: capture failed: {exc}")
        if not ok or not target.is_file():
            return RuntimeResult.fail(
                "screenshot: no capture (portal denied or unavailable and gnome-screenshot missing). "
                "Ask the Senhor to allow screen capture."
            )
        size = target.stat().st_size
        if not self._vision():
            return RuntimeResult.ok(
                f"Screenshot saved at {target} ({size} bytes). The current model has no vision, so the "
                "image was not attached; tell the Senhor where it is or switch to a vision model.",
                path=str(target),
                attached=False,
            )
        if size > MAX_IMAGE_BYTES:
            return RuntimeResult.ok(
                f"Screenshot saved at {target} ({size} bytes), too large to attach (limit {MAX_IMAGE_BYTES}).",
                path=str(target),
                attached=False,
            )
        return RuntimeResult.ok(
            f"[screenshot {target.name}, {size} bytes, attached for visual inspection]",
            image=encode_image(target),
            path=str(target),
            attached=True,
            is_image=True,
        )

    async def _default_capture(self, target: Path, region: str) -> bool:
        if await _portal_capture(target, self.env):
            return True
        return await _gnome_screenshot(target, region, self.env)


async def _run(
    argv: list[str], env: Env, timeout: float, stdin: bytes | None = None, capture: bool = True
) -> tuple[int, bytes]:
    # ``wl-copy`` fica em segundo plano servindo o clipboard: sem capturar a saída, o pipe não
    # prende o ``communicate`` até o timeout.
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE if capture else asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        env=dict(env),
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(stdin), timeout=timeout)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()
        return -1, b""
    return proc.returncode or 0, out


#: Script do portal (gdbus não espera o sinal Response; o Python do sistema com Gio espera).
_PORTAL_SCRIPT = r"""
import sys
from gi.repository import Gio, GLib
bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
loop = GLib.MainLoop()
result = {}
token = "orion%d" % GLib.get_monotonic_time()
sender = bus.get_unique_name()[1:].replace(".", "_")
handle = "/org/freedesktop/portal/desktop/request/%s/%s" % (sender, token)
def on_response(_c, _s, _p, _i, _sig, params):
    code, results = params.unpack()
    result["code"] = code
    result["uri"] = results.get("uri", "")
    loop.quit()
bus.signal_subscribe("org.freedesktop.portal.Desktop", "org.freedesktop.portal.Request",
    "Response", handle, None, Gio.DBusSignalFlags.NO_MATCH_RULE, on_response)
opts = {"handle_token": GLib.Variant("s", token), "interactive": GLib.Variant("b", False)}
bus.call_sync("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
    "org.freedesktop.portal.Screenshot", "Screenshot", GLib.Variant("(sa{sv})", ("", opts)),
    None, Gio.DBusCallFlags.NONE, -1, None)
GLib.timeout_add_seconds(15, loop.quit)
loop.run()
print(result.get("uri", "") if result.get("code") == 0 else "")
"""


async def _portal_capture(target: Path, env: Env) -> bool:
    python = "/usr/bin/python3"
    if not Path(python).exists() or not env.get("DBUS_SESSION_BUS_ADDRESS"):
        return False
    code, out = await _run([python, "-c", _PORTAL_SCRIPT], env, _SCREENSHOT_TIMEOUT_S)
    uri = out.decode("utf-8", errors="replace").strip()
    if code != 0 or not uri.startswith("file://"):
        return False
    source = Path(uri.removeprefix("file://"))
    try:
        shutil.move(str(source), target)
    except OSError:
        return False
    return target.is_file()


async def _gnome_screenshot(target: Path, region: str, env: Env) -> bool:
    binary = shutil.which("gnome-screenshot", path=env.get("PATH"))
    if binary is None:
        return False
    argv = [binary, "-f", str(target)]
    if region == "window":
        argv.insert(1, "-w")
    code, _ = await _run(argv, env, _SCREENSHOT_TIMEOUT_S)
    return code == 0 and target.is_file()


def _clipboard_argv(env: Env, write: bool) -> list[str] | None:
    path = env.get("PATH")
    if env.get("WAYLAND_DISPLAY"):
        tool = shutil.which("wl-copy" if write else "wl-paste", path=path)
        if tool:
            return [tool] if write else [tool, "--no-newline"]
    xclip = shutil.which("xclip", path=path)
    if xclip and env.get("DISPLAY"):
        return [xclip, "-selection", "clipboard", *([] if write else ["-o"])]
    return None


class ClipboardReadTool(BaseTool):
    name = "clipboard_read"
    description = (
        "Read the text in the Senhor's clipboard. Key-like patterns (API keys, tokens, private keys, "
        "password=...) are redacted before you see them."
    )
    input_schema = {"type": "object", "properties": {}}
    read_only = True

    def __init__(self, env: Env | None = None) -> None:
        self._env = env

    @property
    def env(self) -> Env:
        return os.environ if self._env is None else self._env

    async def run(self, **_: Any) -> RuntimeResult:
        if not _graphical(self.env):
            return _no_display()
        argv = _clipboard_argv(self.env, write=False)
        if argv is None:
            return RuntimeResult.fail("clipboard_read: install wl-clipboard (Wayland) or xclip (X11).")
        code, out = await _run(argv, self.env, _CLIPBOARD_TIMEOUT_S)
        if code != 0:
            return RuntimeResult.ok("(clipboard empty or not text)", redacted=0)
        text = out.decode("utf-8", errors="replace")[:_CLIPBOARD_MAX_CHARS]
        clean, redacted = redact_secrets(text)
        note = f"\n[{redacted} trecho(s) com cara de segredo redigido(s)]" if redacted else ""
        return RuntimeResult.ok((clean or "(clipboard empty)") + note, redacted=redacted)


class ClipboardWriteTool(BaseTool):
    name = "clipboard_write"
    description = "Put text in the Senhor's clipboard (replaces what is there)."
    input_schema = {
        "type": "object",
        "properties": {"text": {"type": "string", "description": "Text to copy."}},
        "required": ["text"],
    }

    def __init__(self, env: Env | None = None) -> None:
        self._env = env

    @property
    def env(self) -> Env:
        return os.environ if self._env is None else self._env

    async def run(self, text: str, **_: Any) -> RuntimeResult:
        if not _graphical(self.env):
            return _no_display()
        argv = _clipboard_argv(self.env, write=True)
        if argv is None:
            return RuntimeResult.fail("clipboard_write: install wl-clipboard (Wayland) or xclip (X11).")
        code, _out = await _run(argv, self.env, _CLIPBOARD_TIMEOUT_S, stdin=text.encode("utf-8"), capture=False)
        if code != 0:
            return RuntimeResult.fail(f"clipboard_write: copy failed (exit {code}).")
        return RuntimeResult.ok(f"Copied {len(text)} characters to the clipboard.")


def desktop_tools(home: Path | None = None, vision: Callable[[], bool] = lambda: True) -> list[BaseTool]:
    """As cinco tools de desktop com os caminhos do ``~/.orion`` de *home*."""
    orion_home = home or Path.home() / ".orion"
    return [
        LaunchAppTool(logs_dir=orion_home / "logs" / "apps"),
        OpenUrlTool(),
        ScreenshotTool(cache_dir=orion_home / "cache" / "screens", vision=vision),
        ClipboardReadTool(),
        ClipboardWriteTool(),
    ]
