"""Workspaces de negócio e o escopo ``org`` da memória (ADR-060, v0.5.4 Sprint 2).

Dados de uma organização vivem em ``~/.orion/workspaces/<org>/`` (fora do repositório). Uma
sessão aberta ali (ou numa subpasta) está "na org": fatos ditos nela vão para ``scope=org`` com
``scope_ref=<org>`` e só entram no core quando a sessão está naquele workspace.
"""

from __future__ import annotations

import re
from pathlib import Path

WORKSPACES_DIR = "workspaces"
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def workspaces_root(orion_home: Path) -> Path:
    return orion_home / WORKSPACES_DIR


def org_of(workspace: Path, orion_home: Path) -> str | None:
    """Nome da org se *workspace* fica dentro de ``~/.orion/workspaces/<org>/``."""
    try:
        rel = workspace.resolve().relative_to(workspaces_root(orion_home).resolve())
    except (ValueError, OSError):
        return None
    name = rel.parts[0].lower() if rel.parts else ""
    return name if _NAME.match(name) else None


def known_orgs(orion_home: Path) -> set[str]:
    """Orgs com pasta em ``~/.orion/workspaces/``."""
    root = workspaces_root(orion_home)
    try:
        return {p.name.lower() for p in root.iterdir() if p.is_dir() and _NAME.match(p.name.lower())}
    except OSError:
        return set()
