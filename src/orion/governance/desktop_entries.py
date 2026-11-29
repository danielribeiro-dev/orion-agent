"""Entradas ``.desktop`` instaladas (ADR-054, v0.5.4 Sprint 1).

``launch_app`` é Livre para um app instalado (entrada ``.desktop`` nas pastas XDG) e
Classificada para um binário solto. A faixa e a tool usam a mesma busca, que só lê arquivos.
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass
from pathlib import Path

#: Códigos de campo da especificação Desktop Entry que não viram argumentos.
_FIELD_CODES = re.compile(r"%[fFuUdDnNickvm]")


@dataclass(frozen=True)
class DesktopEntry:
    desktop_id: str
    name: str
    exec_argv: tuple[str, ...]
    path: Path
    terminal: bool = False


def application_dirs(home: Path | None = None, env: dict[str, str] | None = None) -> list[Path]:
    """Pastas ``applications`` do XDG, do usuário para o sistema (flatpak e snap incluídos)."""
    env = dict(os.environ) if env is None else env
    home = home or Path.home()
    data_home = Path(env.get("XDG_DATA_HOME") or home / ".local/share")
    data_dirs = [Path(p) for p in (env.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":") if p]
    extra = [
        home / ".local/share/flatpak/exports/share",
        Path("/var/lib/flatpak/exports/share"),
        Path("/var/lib/snapd/desktop"),
    ]
    seen: list[Path] = []
    for base in [data_home, *data_dirs, *extra]:
        candidate = base / "applications"
        if candidate not in seen:
            seen.append(candidate)
    return seen


def _parse(path: Path) -> DesktopEntry | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    values: dict[str, str] = {}
    in_main = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_main = stripped == "[Desktop Entry]"
            continue
        if in_main and "=" in stripped and not stripped.startswith("#"):
            key, value = stripped.split("=", 1)
            values.setdefault(key.strip(), value.strip())
    if values.get("Type", "Application") != "Application" or values.get("Hidden") == "true":
        return None
    exec_line = _FIELD_CODES.sub("", values.get("Exec", "")).replace("%%", "%")
    try:
        argv = tuple(a for a in shlex.split(exec_line) if a)
    except ValueError:
        return None
    if not argv:
        return None
    return DesktopEntry(
        desktop_id=path.stem,
        name=values.get("Name", path.stem),
        exec_argv=argv,
        path=path,
        terminal=values.get("Terminal") == "true",
    )


def find_desktop_entry(name: str, dirs: list[Path] | None = None) -> DesktopEntry | None:
    """Entrada por id (``org.gnome.Calculator``), nome visível ou programa do ``Exec``."""
    wanted = name.strip().removesuffix(".desktop")
    if not wanted or "/" in wanted:
        return None
    folders = [d for d in (dirs if dirs is not None else application_dirs()) if d.is_dir()]
    for folder in folders:
        exact = folder / f"{wanted}.desktop"
        if exact.is_file():
            entry = _parse(exact)
            if entry is not None:
                return entry
    lowered = wanted.lower()
    fallback: DesktopEntry | None = None
    for folder in folders:
        for path in sorted(folder.glob("*.desktop")):
            entry = _parse(path)
            if entry is None:
                continue
            if entry.name.lower() == lowered or entry.desktop_id.lower() == lowered:
                return entry
            if fallback is None and (
                os.path.basename(entry.exec_argv[0]) == wanted or entry.desktop_id.lower().endswith("." + lowered)
            ):
                fallback = entry
    return fallback
