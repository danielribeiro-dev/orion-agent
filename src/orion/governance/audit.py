"""
O.R.I.O.N — Audit Logger
Append-only structured audit trail for all actions validated by the PEP.

File: ~/.orion/audit.log
Format: one JSON object per line (JSON-Lines).

Each entry contains:
  - timestamp     : ISO-8601 UTC
  - action_id     : UUID of the Action event
  - tool          : tool name
  - params        : tool parameters (sanitised)
  - level         : ActionLevel integer
  - user_authorized : True = human confirmed | False = auto-approved by policy
  - result_status : "pending" | "success" | "denied" | "error"
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

def _default_log_path() -> Path:
    """Lido na hora (HOME isolado nos testes, CA-06); nunca congelado na importação."""
    return Path.home() / ".orion" / "audit.log"


class AuditLogger:
    """Append-only audit logger for governance events.

    Writes one JSON-Lines record per action to *log_path*.
    The file is opened in append mode on every write to survive process
    restarts and avoid file-descriptor leaks in daemon mode.
    """

    def __init__(self, log_path: Path | None = None, agent_id: str | None = None) -> None:
        self._path: Path = log_path or _default_log_path()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._agent_id = agent_id

    @property
    def agent_id(self) -> str | None:
        return self._agent_id

    def with_agent(self, agent_id: str) -> AuditLogger:
        """Logger sobre o mesmo arquivo cujos registros carregam *agent_id* (subagents)."""
        return AuditLogger(self._path, agent_id=agent_id)

    @property
    def log_path(self) -> Path:
        return self._path

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def log(
        self,
        *,
        action_id: str,
        tool: str,
        params: dict[str, Any],
        level: int,
        user_authorized: bool,
        result_status: str,
        decision_source: str | None = None,
    ) -> None:
        """Write a single audit record.

        Args:
            action_id       : UUID of the Action event.
            tool            : Name of the tool being audited.
            params          : Parameters passed to the tool (will be
                              serialised; non-serialisable values are
                              replaced with their string representation).
            level           : ActionLevel integer value.
            user_authorized : Whether a human explicitly approved this action.
            result_status   : One of "pending", "success", "denied", "error".
            decision_source : Who decided: "mode", "rule", "ledger", "user",
                              "user_escalation" or "hook".
        """
        record = {
            "timestamp": datetime.now(UTC).isoformat(),
            "action_id": action_id,
            "tool": tool,
            "params": _safe_json(params),
            "level": level,
            "user_authorized": user_authorized,
            "result_status": result_status,
        }
        if decision_source:
            record["decision_source"] = decision_source
        self._append(record)

    def log_result(self, *, action_id: str, tool: str, status: str, detail: str = "") -> None:
        """Close a "pending" record with the execution outcome (append-only)."""
        record = {
            "timestamp": datetime.now(UTC).isoformat(),
            "action_id": action_id,
            "tool": tool,
            "event": "result",
            "result_status": status,
        }
        if detail:
            record["detail"] = detail[:500]
        self._append(record)

    def log_event(self, *, kind: str, detail: dict[str, Any]) -> None:
        """Record a non-action event (e.g. a hook execution)."""
        self._append(
            {
                "timestamp": datetime.now(UTC).isoformat(),
                "event": kind,
                "detail": _safe_json(detail),
            }
        )

    def log_denied(
        self,
        *,
        action_id: str,
        tool: str,
        params: dict[str, Any],
        level: int,
        reason: str,
        decision_source: str | None = None,
    ) -> None:
        """Convenience helper for recording a PEP denial."""
        record = {
            "timestamp": datetime.now(UTC).isoformat(),
            "action_id": action_id,
            "tool": tool,
            "params": _safe_json(params),
            "level": level,
            "user_authorized": False,
            "result_status": "denied",
            "denial_reason": reason,
        }
        if decision_source:
            record["decision_source"] = decision_source
        self._append(record)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _append(self, record: dict[str, Any]) -> None:
        """Write *record* as a single JSON-Lines entry."""
        if self._agent_id:
            record = {**record, "agent_id": self._agent_id}
        line = json.dumps(record, ensure_ascii=False)
        try:
            with self._path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError as exc:
            # Never crash the agent because of a logging failure
            logger.error("AuditLogger: failed to write to %s: %s", self._path, exc)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _safe_json(params: dict[str, Any]) -> dict[str, Any]:
    """Return a JSON-safe copy of *params*, converting non-serialisable values."""
    safe: dict[str, Any] = {}
    for k, v in params.items():
        try:
            json.dumps(v)
            safe[k] = v
        except (TypeError, ValueError):
            safe[k] = repr(v)
    return safe
