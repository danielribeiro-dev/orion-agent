"""Interruptor do Senhor (``/pausar``, ADR-057/059): para missões e, na Sprint 3, envios.

Um arquivo ``~/.orion/paused`` (estado protegido: nenhuma tool o cria ou apaga). Missões checam
antes de cada passo; o daemon cancela a missão em curso na hora. Só o Senhor (Telegram, TUI,
IPC) liga e desliga.
"""

from __future__ import annotations

import contextlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

PAUSE_FILE = "paused"


class PauseSwitch:
    def __init__(self, home: Path) -> None:
        self._path = home / PAUSE_FILE

    def is_paused(self) -> bool:
        return self._path.exists()

    def pause(self, by: str, reason: str = "") -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"by": by, "reason": reason[:200], "at": datetime.now(UTC).isoformat()}
        fd = os.open(self._path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload) + "\n")

    def resume(self) -> bool:
        if not self._path.exists():
            return False
        with contextlib.suppress(FileNotFoundError):
            self._path.unlink()
        return True

    def info(self) -> dict[str, str]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
