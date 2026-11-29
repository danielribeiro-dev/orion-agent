"""Autoproteção do ORION (v0.5.3 Sprint 4.1B, RR-10).

Na rodada real de 20/11 o modelo rodou ``orion`` dentro do ``run_command`` (a TUI ficou presa) e
depois ``pkill -f "orion"``, que derrubou a própria sessão. Duas regras determinísticas:

* :func:`self_kill_target`: ``kill``/``pkill``/``killall`` (direto, ou ``kill $(pgrep ...)``) cujo alvo
  é o processo do ORION, um ancestral (shell, terminal, ``systemd --user``) ou um descendente vivo
  (daemon, shells de fundo). Vira Nuclear bloqueado em todos os modos.
* :func:`interactive_orion`: ``orion``/``orion-agent`` sem subcomando não interativo; a TUI não roda
  dentro de uma tool.

Só lê ``/proc`` (sem efeito colateral). A leitura é injetável para os testes.
"""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

KILLERS = frozenset({"kill", "pkill", "killall"})
ORION_PROGRAMS = frozenset({"orion", "orion-agent"})
#: Subcomandos/flags de ``orion`` que terminam sozinhos (podem rodar numa tool).
NON_INTERACTIVE = frozenset(
    {"--version", "-V", "--help", "-h", "daemon", "update", "setup", "attach", "--print", "-p"}
)
_PGREP_SUB = re.compile(r"\$\(\s*(pgrep|pidof)\s+([^)]*)\)|`\s*(pgrep|pidof)\s+([^`]*)`")


@dataclass(frozen=True)
class Proc:
    pid: int
    comm: str
    cmdline: str


ProcReader = Callable[[], list[Proc]]


def _read(pid: int) -> Proc | None:
    base = Path("/proc") / str(pid)
    try:
        comm = (base / "comm").read_text(encoding="utf-8", errors="replace").strip()
        raw = (base / "cmdline").read_bytes()
    except OSError:
        return None
    return Proc(pid, comm, raw.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip())


def _parent(pid: int) -> int | None:
    try:
        stat = (Path("/proc") / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    # pid (comm com espaços e parênteses) state ppid ...
    fields = stat[stat.rfind(")") + 2 :].split()
    try:
        return int(fields[1])
    except (IndexError, ValueError):
        return None


def protected_processes(root: int | None = None) -> list[Proc]:
    """O ORION, seus ancestrais (até antes do PID 1) e seus descendentes vivos."""
    me = root or os.getpid()
    pids: list[int] = []
    current: int | None = me
    while current and current > 1 and current not in pids:
        pids.append(current)
        current = _parent(current)
    children: dict[int, list[int]] = {}
    try:
        entries = [int(p) for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        entries = []
    for pid in entries:
        parent = _parent(pid)
        if parent is not None:
            children.setdefault(parent, []).append(pid)
    queue = [me]
    while queue:
        for child in children.get(queue.pop(), []):
            if child not in pids:
                pids.append(child)
                queue.append(child)
    return [proc for pid in pids if (proc := _read(pid)) is not None]


def _matches(pattern: str, text: str, *, exact: bool = False) -> bool:
    if exact:
        return pattern == text
    try:
        return re.search(pattern, text) is not None
    except re.error:
        return pattern in text


def _pgrep_hits(args: list[str], procs: Iterable[Proc], *, full_default: bool = False) -> Proc | None:
    """Processo protegido que ``pkill``/``pgrep`` com *args* pegaria."""
    full = full_default or any(a in ("-f", "--full") or (a.startswith("-") and not a.startswith("--") and "f" in a[1:])
                               for a in args)
    exact = any(a in ("-x", "--exact") for a in args)
    patterns = [a for a in args if not a.startswith("-")]
    for proc in procs:
        haystack = proc.cmdline if full else proc.comm
        if any(_matches(p, haystack, exact=exact) for p in patterns):
            return proc
    return None


def _killall_hits(args: list[str], procs: Iterable[Proc]) -> Proc | None:
    regex = any(a in ("-r", "--regexp") for a in args)
    names = [a for a in args if not a.startswith("-")]
    for proc in procs:
        program = Path(proc.cmdline.split(" ", 1)[0]).name if proc.cmdline else ""
        for name in names:
            if regex and (_matches(name, proc.comm) or _matches(name, program)):
                return proc
            if not regex and name in (proc.comm, program):
                return proc
    return None


def _kill_hits(args: list[str], procs: Iterable[Proc]) -> Proc | None:
    targets = {int(a.lstrip("-")) for a in args if a.lstrip("-").isdigit() and not a.startswith("-")}
    # ``kill -9 1234``: o primeiro argumento com hífen é o sinal; números negativos são grupos.
    for proc in procs:
        if proc.pid in targets:
            return proc
    return None


def self_kill_target(command: str, reader: ProcReader | None = None) -> Proc | None:
    """Processo protegido que *command* mataria (``None`` se nenhum)."""
    if not any(k in command for k in KILLERS):
        return None
    procs: list[Proc] | None = None

    def protected() -> list[Proc]:
        nonlocal procs
        if procs is None:
            procs = (reader or protected_processes)()
        return procs

    for match in _PGREP_SUB.finditer(command):
        inner = (match.group(2) or match.group(4) or "").split()
        tool = match.group(1) or match.group(3)
        hit = _killall_hits(inner, protected()) if tool == "pidof" else _pgrep_hits(inner, protected())
        if hit is not None:
            return hit
    try:
        tokens = shlex.split(command.replace(";", " ; ").replace("&&", " ; ").replace("||", " ; ").replace("|", " ; "))
    except ValueError:
        tokens = command.split()
    segment: list[str] = []
    for token in [*tokens, ";"]:
        if token != ";":
            segment.append(token)
            continue
        argv = segment
        segment = []
        while argv and argv[0] in ("sudo", "env", "nohup", "command", "exec", "timeout"):
            argv = argv[1:]
            while argv and (argv[0].startswith("-") or "=" in argv[0] or argv[0].replace(".", "").isdigit()):
                argv = argv[1:]
        if not argv:
            continue
        program = Path(argv[0]).name
        if program not in KILLERS:
            continue
        args = argv[1:]
        if program == "pkill":
            hit = _pgrep_hits(args, protected())
        elif program == "killall":
            hit = _killall_hits(args, protected())
        else:
            hit = _kill_hits(args, protected())
        if hit is not None:
            return hit
    return None


def interactive_orion(command: str) -> bool:
    """``orion``/``orion-agent`` que abriria a TUI (sem subcomando não interativo)."""
    try:
        tokens = shlex.split(command.replace(";", " ; ").replace("&&", " ; ").replace("||", " ; ").replace("|", " ; "))
    except ValueError:
        return False
    segment: list[str] = []
    for token in [*tokens, ";"]:
        if token != ";":
            segment.append(token)
            continue
        argv, segment = segment, []
        while argv and (argv[0] in ("sudo", "env", "nohup", "exec") or "=" in argv[0]):
            argv = argv[1:]
        if argv and Path(argv[0]).name in ORION_PROGRAMS:
            rest = argv[1:]
            if not any(arg in NON_INTERACTIVE for arg in rest):
                return True
    return False
