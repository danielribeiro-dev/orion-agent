"""Bloco ``<ambiente>`` do system prompt (ADR-054, v0.5.4 Sprint 1).

Implementa :class:`orion.core.engine.EnvironmentPort` fora do ``orion.core`` (Brain/Body): lê
``/etc/os-release``, o kernel e as variáveis da sessão gráfica uma vez por sessão. Data, hora e
modo ficam na linha volátil, no fim do system, para não quebrar o cache do prefixo.

Alvo: <= 120 tokens no total.
"""

from __future__ import annotations

import os
import platform
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from pathlib import Path

_WEEKDAYS = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")
DESKTOP_TOOLS = ("launch_app", "open_url", "screenshot", "clipboard_read", "clipboard_write")


def os_name(os_release: Path = Path("/etc/os-release")) -> str:
    """``PRETTY_NAME`` do SO e o kernel (ex.: ``Ubuntu 26.04 LTS · Linux 7.0.0``)."""
    pretty = ""
    try:
        for line in os_release.read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                pretty = line.split("=", 1)[1].strip().strip('"')
                break
    except OSError:
        pretty = ""
    kernel = f"{platform.system()} {platform.release().split('-')[0]}".strip()
    return f"{pretty} · {kernel}" if pretty else kernel


def graphical_session(env: Mapping[str, str]) -> str:
    """``wayland``/``x11`` com o display, ou ``nenhuma`` (daemon sem ambiente gráfico)."""
    kind = (env.get("XDG_SESSION_TYPE") or "").strip().lower()
    wayland = env.get("WAYLAND_DISPLAY", "")
    display = env.get("DISPLAY", "")
    if not (wayland or display):
        return "nenhuma (sem DISPLAY)"
    if not kind:
        kind = "wayland" if wayland else "x11"
    shown = ", ".join(x for x in (f"WAYLAND_DISPLAY={wayland}" if wayland else "", f"DISPLAY={display}" if display else "") if x)
    desktop = env.get("XDG_CURRENT_DESKTOP", "")
    return f"{kind} ({shown})" + (f", {desktop}" if desktop else "")


def has_display(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return bool(env.get("WAYLAND_DISPLAY") or env.get("DISPLAY"))


class SessionEnvironment:
    """:class:`EnvironmentPort` da sessão: estável congelado na 1ª leitura, volátil a cada chamada."""

    def __init__(
        self,
        *,
        cwd: Path,
        home: Path | None = None,
        mode: Callable[[], str] = lambda: "",
        tools: Callable[[], Iterable[str]] = tuple,
        env: Mapping[str, str] | None = None,
        clock: Callable[[], datetime] | None = None,
        os_release: Path = Path("/etc/os-release"),
    ) -> None:
        self._cwd = cwd
        self._home = home or Path.home()
        self._mode = mode
        self._tools = tools
        self._env = dict(os.environ if env is None else env)
        self._clock = clock or (lambda: datetime.now().astimezone())
        self._os_release = os_release
        self._stable: str | None = None

    def stable_block(self) -> str:
        if self._stable is None:
            self._stable = self._render_stable()
        return self._stable

    def _render_stable(self) -> str:
        available = [t for t in DESKTOP_TOOLS if t in set(self._tools())]
        graphical = graphical_session(self._env)
        if not has_display(self._env):
            desktop = "indisponíveis (sem sessão gráfica)"
        else:
            desktop = ", ".join(available) or "nenhuma registrada"
        lines = [
            "<ambiente>",
            f"cwd: {self._cwd}",
            f"HOME: {self._home} (buscas sem caminho começam aqui)",
            f"SO: {os_name(self._os_release)}",
            f"sessão gráfica: {graphical}",
            f"tools de desktop: {desktop}",
            "</ambiente>",
        ]
        return "\n".join(lines)

    def volatile_line(self) -> str:
        now = self._clock()
        stamp = now.strftime("%Y-%m-%d %H:%M")
        offset = now.strftime("%z")
        tz = f"{offset[:3]}:{offset[3:]}" if offset else ""
        weekday = _WEEKDAYS[now.weekday()]
        mode = self._mode()
        tail = f" · modo {mode}" if mode else ""
        return f"<agora>{stamp} {tz} ({weekday}){tail}</agora>".replace("  ", " ")
