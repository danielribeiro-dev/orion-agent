"""Caminhada podada de diretórios para buscas sem caminho (ADR-054, v0.5.4 Sprint 1).

Sem ``path``, ``glob``, ``grep`` e ``search_files`` começam no HOME do Senhor (não no cwd): o
modelo acha ``notas-reuniao.md`` sem saber onde está. Para não varrer o disco inteiro, a
caminhada poda pastas de ruído (``node_modules``, ``.git``, ``.cache``, lixeira), pula pastas
ocultas por padrão e para num teto de arquivos visitados.
"""

from __future__ import annotations

import fnmatch
import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

#: Pastas nunca visitadas (por nome).
PRUNED_NAMES = frozenset(
    {
        ".git",
        "__pycache__",
        "node_modules",
        ".venv",
        "venv",
        ".tox",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        ".eggs",
        ".cache",
        "site-packages",
    }
)
#: Pastas nunca visitadas (relativas ao HOME).
PRUNED_HOME_PATHS = (".local/share/Trash", "snap", ".orion")
#: Teto padrão de arquivos visitados numa busca a partir do HOME.
DEFAULT_MAX_VISITED = 20_000


def home_root(path: str | None) -> tuple[Path, bool]:
    """(raiz, começou no HOME?) para o ``path`` recebido pela tool.

    O próprio HOME, ou um ancestral dele (``/``, ``/home``), conta como busca a partir do HOME:
    caminhada podada e com teto (Sprint 2.1). Sem isso, ``path="/home/x"`` varria tudo sem teto.
    """
    home = Path.home()
    if path is None or not str(path).strip():
        return home, True
    root = Path(str(path)).expanduser()
    try:
        resolved = root.resolve()
    except OSError:
        return root, False
    if resolved == home.resolve() or resolved in home.resolve().parents:
        return (home if resolved == home.resolve() else root), True
    return root, False


def wants_hidden(pattern: str) -> bool:
    """O padrão nomeia uma pasta ou arquivo oculto (``**/.config/*``)? Então a caminhada os inclui."""
    return any(part.startswith(".") and part not in (".", "..") for part in pattern.split("/"))


@dataclass
class Walk:
    """Iterador de arquivos com poda; ``capped`` diz se o teto foi atingido."""

    root: Path
    include_hidden: bool = False
    max_visited: int = DEFAULT_MAX_VISITED
    visited: int = 0
    capped: bool = False
    _pruned: tuple[Path, ...] = field(default=(), init=False)

    def __post_init__(self) -> None:
        home = Path.home()
        self._pruned = tuple(home / p for p in PRUNED_HOME_PATHS)

    def __iter__(self) -> Iterator[Path]:
        for current, dirs, files in os.walk(self.root, followlinks=False):
            base = Path(current)
            dirs[:] = sorted(
                d
                for d in dirs
                if d not in PRUNED_NAMES
                and not d.endswith(".egg-info")
                and (self.include_hidden or not d.startswith("."))
                and (base / d) not in self._pruned
            )
            for name in sorted(files):
                if not self.include_hidden and name.startswith("."):
                    continue
                self.visited += 1
                if self.visited > self.max_visited:
                    self.capped = True
                    return
                yield base / name


def matches_glob(rel: str, pattern: str) -> bool:
    """Padrão de glob contra o caminho relativo (``*.md`` casa em qualquer profundidade)."""
    stripped = pattern
    while stripped.startswith("**/"):
        stripped = stripped[3:]
    if "**" in stripped:
        return fnmatch.fnmatch(rel, stripped.replace("**/", "*").replace("**", "*"))
    return PurePosixPath(rel).match(stripped)


def cap_note(walk: Walk) -> str:
    if not walk.capped:
        return ""
    return (
        f"\n[busca parou depois de {walk.max_visited} arquivos visitados a partir de {walk.root}; "
        "passe 'path' para estreitar]"
    )
