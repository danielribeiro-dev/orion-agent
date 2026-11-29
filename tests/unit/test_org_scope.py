"""Escopo ``org`` da memória (ADR-060, v0.5.4 Sprint 2, item 5)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from orion.memory.core_block import CoreBlock
from orion.memory.facts_store import FactsStore
from orion.memory.models import FactEntry, FactScope, FactStatus
from orion.memory.org import known_orgs, org_of
from orion.memory.steward import MemorySteward
from orion.memory.tools import MemorizeTool


@pytest.fixture
def store(tmp_path: Path) -> FactsStore:
    s = FactsStore(tmp_path / "facts.db")
    s.initialize()
    yield s
    s.close()


def test_org_of_and_known(tmp_path: Path) -> None:
    home = tmp_path / ".orion"
    ws = home / "workspaces" / "talkcode"
    (ws / "mcp").mkdir(parents=True)
    (home / "workspaces" / "Bad Name").mkdir()
    assert org_of(ws, home) == "talkcode"
    assert org_of(ws / "mcp", home) == "talkcode"
    assert org_of(home, home) is None
    assert org_of(tmp_path / "repo", home) is None
    assert known_orgs(home) == {"talkcode"}
    assert known_orgs(tmp_path / "nada") == set()


def test_memorize_org_scope(store: FactsStore) -> None:
    outside = MemorizeTool(store)
    refused = outside.execute({"key": "cnpj", "value": "x", "category": "ORG", "scope": "org"})
    assert not refused.success and "workspace" in (refused.error or "")
    tool = MemorizeTool(store)
    tool.set_context(project="/home/u/.orion/workspaces/talkcode", org="talkcode")
    ok = tool.execute({"key": "nicho", "value": "clínicas", "category": "ORG", "scope": "org", "status": "CONFIRMED"})
    assert ok.success
    fact = store.get("nicho")
    assert fact is not None and fact.scope == FactScope.ORG and fact.scope_ref == "talkcode"
    # "projeto" dentro do workspace da org vira org
    tool.execute({"key": "site", "value": "talkcode.dev", "category": "ORG", "scope": "project"})
    site = store.get("site")
    assert site is not None and site.scope == FactScope.ORG and site.scope_ref == "talkcode"
    assert tool.execute({"key": "k", "value": "v", "category": "X", "scope": "planeta"}).success is False


def _confirmed(store: FactsStore, key: str, value: str, scope: FactScope, ref: str | None) -> None:
    store.upsert(
        FactEntry(key=key, value=value, category="ORG", status=FactStatus.CONFIRMED, confidence=1.0,
                  source="user", scope=scope, scope_ref=ref)
    )


def test_core_includes_org_facts_only_inside_workspace(store: FactsStore) -> None:
    _confirmed(store, "nicho", "clínicas de estética", FactScope.ORG, "talkcode")
    _confirmed(store, "editor", "VS Code", FactScope.GLOBAL, None)
    inside = CoreBlock(store, project="/x/.orion/workspaces/talkcode", org="talkcode").render()
    assert "clínicas de estética" in inside and "This organization (talkcode)" in inside
    assert "VS Code" in inside
    outside = CoreBlock(store, project=None).render()
    assert "clínicas" not in outside and "VS Code" in outside
    other = CoreBlock(store, project="/x/.orion/workspaces/outra", org="outra").render()
    assert "clínicas" not in other


def scripted(*replies: Any) -> Any:
    queue = list(replies)

    async def model(system: str, user: str) -> str:
        reply = queue.pop(0)
        return json.dumps(reply(user) if callable(reply) else reply)

    return model


def ref(delta: str) -> str:
    return [line.split("]")[0][1:] for line in delta.splitlines() if line.startswith("[user_msg:")][-1]


async def test_steward_maps_project_to_org_and_refuses_org_outside(store: FactsStore) -> None:
    model = scripted(
        lambda d: {"ops": [{"op": "ADD", "key": "ticket_medio", "value": "projetos sob medida", "scope": "project", "evidence_refs": [ref(d)]}]},
    )
    steward = MemorySteward(store, model, project="/x/.orion/workspaces/talkcode")
    steward.org = "talkcode"
    steward.observe_user("lembre: a TalkCode faz projetos sob medida", session_id="s1", index=0)
    await steward.run("saliência")
    fact = store.get("ticket_medio")
    assert fact is not None and fact.scope == FactScope.ORG and fact.scope_ref == "talkcode"

    model2 = scripted(
        lambda d: {"ops": [{"op": "ADD", "key": "cliente_x", "value": "y", "scope": "org", "evidence_refs": [ref(d)]}]},
    )
    home = MemorySteward(store, model2, project=None)
    home.observe_user("o cliente x é y", session_id="s2", index=0)
    report = await home.run("saliência")
    assert report.rejected == 1 and store.get("cliente_x") is None


def test_session_wires_org(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from orion.tui.session import AgentSession

    monkeypatch.setenv("ORION_RECALL", "0")
    home = tmp_path / ".orion"
    ws = home / "workspaces" / "talkcode"
    ws.mkdir(parents=True)
    session = AgentSession(workspace=ws, home=home, daily=False)
    try:
        assert session.org_ref == "talkcode"
        memorize = session.runtime.get_tool("memorize")
        assert memorize is not None and memorize._org == "talkcode"  # noqa: SLF001
    finally:
        session.shutdown()
