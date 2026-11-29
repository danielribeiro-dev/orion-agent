"""
O.R.I.O.N — Observações locais (v0.5.3 Sprint 4, ADR-050 §9)

Saídas de tools de LEITURA LOCAL viram uma observação compacta por chamada: o caminho ou
comando e até 12 linhas relevantes escolhidas de forma determinística (manifestos como
``pyproject.toml``, ``package.json``, ``docker-compose*``, ``.env.example`` e linhas com versões
têm prioridade). Elas entram no delta do Mordomo com id ``tool_obs:<id>`` e podem sustentar
fatos ``scope=project|device`` (``source=tool``).

Saídas de ``web_*`` e de MCP **nunca** viram observação: conteúdo externo é dado não
confiável e não pode virar fato (nem sobre o Senhor, nem sobre o projeto).
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any

MAX_LINES = 12
MAX_LINE_CHARS = 160

LOCAL_READ_TOOLS = frozenset({"read_file", "search_files", "list_dir", "glob", "grep"})
"""Tools de leitura local cujas saídas viram observação (``run_command`` só se for leitura)."""

#: Comandos de leitura que descrevem o projeto ou a máquina.
READ_COMMANDS = frozenset(
    {
        "cat", "head", "tail", "ls", "uname", "lsblk", "lscpu", "free", "df", "nvidia-smi",
        "hostnamectl", "lsb_release", "whoami", "id", "env", "printenv", "which", "type",
    }
)
READ_SUBCOMMANDS = {
    "git": {"log", "status", "remote", "branch", "describe", "rev-parse", "config", "tag"},
    "docker": {"ps", "images", "version"},
    "pip": {"list", "show", "freeze"},
    "npm": {"ls", "list", "view"},
    "uv": {"pip"},
    "poetry": {"show", "version"},
    "systemctl": {"status", "is-active", "list-units"},
}
VERSION_FLAGS = frozenset({"--version", "-V", "version", "-v"})

_MANIFESTS = re.compile(
    r"(pyproject\.toml|setup\.cfg|setup\.py|requirements[\w.-]*\.txt|package\.json|Cargo\.toml|go\.mod|"
    r"docker-compose[\w.-]*\.ya?ml|compose\.ya?ml|Dockerfile|\.env\.example|Makefile|\.tool-versions|"
    r"\.python-version|\.nvmrc|CLAUDE\.md|ORION\.md|README\.md)$",
    re.IGNORECASE,
)
_KEY_LINE = re.compile(
    r"(version|python|requires|name\s*=|\"name\"|image:|FROM\s|engine|database|postgres|mysql|redis|"
    r"node|framework|dependencies|license|description|remote|origin|branch|kernel|cuda|driver)",
    re.IGNORECASE,
)
_VERSION_IN_LINE = re.compile(r"\d+\.\d+")
_NOISE = re.compile(r"^\s*($|#|//|[-=*_]{3,}\s*$|[{}\[\](),;]+\s*$)")


@dataclass(frozen=True)
class LocalObservation:
    """Uma leitura local resumida (o Mordomo cita ``ref``)."""

    obs_id: str
    tool: str
    subject: str
    lines: tuple[str, ...]
    session_id: str = ""

    @property
    def ref(self) -> str:
        return f"tool_obs:{self.obs_id}"

    def render(self) -> str:
        body = "\n".join(f"  {line}" for line in self.lines)
        return f"[{self.ref}] {self.tool} {self.subject}\n{body}".rstrip()


def is_read_command(command: str) -> bool:
    """``git status``, ``cat pyproject.toml``, ``python --version``... (nunca pipes nem escrita)."""
    if any(token in command for token in ("|", ">", ";", "&&", "||", "`", "$(")):
        return False
    try:
        argv = shlex.split(command)
    except ValueError:
        return False
    if not argv:
        return False
    program = PurePath(argv[0]).name
    if program == "sudo":
        return False
    if program in READ_COMMANDS:
        return True
    if program in READ_SUBCOMMANDS:
        return len(argv) > 1 and argv[1] in READ_SUBCOMMANDS[program]
    return len(argv) == 2 and argv[1] in VERSION_FLAGS


def _clip(line: str) -> str:
    line = line.rstrip()
    return line if len(line) <= MAX_LINE_CHARS else line[: MAX_LINE_CHARS - 1] + "…"


def select_lines(output: str, subject: str = "", limit: int = MAX_LINES) -> tuple[str, ...]:
    """Até *limit* linhas relevantes, sempre as mesmas para a mesma entrada (sem modelo).

    Ordem de preferência: linhas com chave conhecida (versão, nome, imagem, banco...) ou com
    número de versão; depois as primeiras linhas com conteúdo. A ordem original é mantida.
    """
    rows = [row for row in output.splitlines() if not _NOISE.match(row)]
    if not rows:
        return ()
    manifest = bool(_MANIFESTS.search(PurePath(subject).name)) if subject else False
    scored: list[tuple[int, int]] = []
    for index, row in enumerate(rows):
        score = 0
        if _KEY_LINE.search(row):
            score += 2
        if _VERSION_IN_LINE.search(row):
            score += 1
        if manifest and index < 40:
            score += 1
        scored.append((score, index))
    preferred = sorted(i for s, i in sorted(scored, key=lambda t: (-t[0], t[1]))[:limit] if s > 0)
    chosen = preferred[:limit]
    if len(chosen) < limit:
        for _score, index in scored:
            if index not in chosen:
                chosen.append(index)
            if len(chosen) >= limit:
                break
    return tuple(_clip(rows[i]) for i in sorted(chosen))


def observe(tool: str, params: dict[str, Any], output: str, *, obs_id: str, session_id: str = "") -> LocalObservation | None:
    """Observação de uma chamada, ou ``None`` (não é leitura local, falhou ou veio de fora)."""
    if tool.startswith("web_") or tool.startswith("mcp__") or "__" in tool or not output.strip():
        return None
    if tool == "run_command":
        command = " ".join(str(params.get("command", "")).split())
        if not is_read_command(command):
            return None
        subject = command
    elif tool in LOCAL_READ_TOOLS:
        subject = str(params.get("path") or params.get("pattern") or params.get("query") or "")
    else:
        return None
    lines = select_lines(output, subject if tool == "read_file" else "")
    if not lines:
        return None
    return LocalObservation(obs_id=obs_id, tool=tool, subject=subject[:200], lines=lines, session_id=session_id)
