"""Modo de arquivo nas escritas atômicas (v0.5.3 Sprint 4.1B, RR-12).

``tempfile.mkstemp`` cria o temporário com ``0600``; depois do ``os.replace`` o arquivo final ficava
``0600``: todo arquivo novo do ORION ignorava o ``umask`` do Senhor e editar um script executável
tirava o ``+x``. Antes do ``replace``, o temporário recebe o modo certo.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

_FALLBACK_UMASK = 0o022


def current_umask() -> int:
    """``umask`` do processo sem alterá-lo (``/proc/self/status``; reserva 022)."""
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("Umask:"):
                return int(line.split()[1], 8)
    except (OSError, ValueError, IndexError):
        pass
    return _FALLBACK_UMASK


def target_mode(path: Path) -> int:
    """Modo que o arquivo deve ter: o atual, se existe; senão ``0666 & ~umask`` (como ``open``)."""
    try:
        return stat.S_IMODE(path.stat().st_mode)
    except OSError:
        return 0o666 & ~current_umask()


def apply_mode(fd: int, path: Path) -> None:
    """Aplica :func:`target_mode` ao temporário aberto em *fd* (antes do ``os.replace``)."""
    os.fchmod(fd, target_mode(path))
