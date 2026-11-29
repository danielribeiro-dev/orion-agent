"""Mordomo da Memória com modelo roteirizado (v0.5.3 Sprint 4, ADR-050, CA-10)."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from orion.memory.facts_store import FactsStore
from orion.memory.models import FactEntry, FactScope, FactStatus
from orion.memory.observations import observe
from orion.memory.steward import MemorySteward, StewardOp, parse_output


@pytest.fixture
def store(tmp_path: Path) -> FactsStore:
    s = FactsStore(tmp_path / "facts.db")
    s.initialize()
    yield s
    s.close()


def scripted(*replies: Any) -> tuple[Callable[[str, str], Awaitable[str]], list[str]]:
    """Modelo falso: cada resposta é um dict de ops ou uma função ``delta -> dict``."""
    queue = list(replies)
    seen: list[str] = []

    async def model(system: str, user: str) -> str:
        seen.append(user)
        reply = queue.pop(0)
        payload = reply(user) if callable(reply) else reply
        return payload if isinstance(payload, str) else json.dumps(payload)

    return model, seen


def ref(delta: str, kind: str = "user_msg", last: bool = True) -> str:
    refs = [line.split("]")[0][1:] for line in delta.splitlines() if line.startswith(f"[{kind}:")]
    return refs[-1] if last else refs[0]


def op(**kw: Any) -> dict[str, Any]:
    return {"ops": [kw]}


class TestParsing:
    def test_json_with_noise_and_bad_ops(self) -> None:
        out = parse_output('Claro:\n```json\n{"ops": [{"op": "add", "key": "Editor Favorito", "value": "nvim"}]}\n```')
        assert out.ops[0].op == "ADD" and out.ops[0].key == "editor_favorito"
        with pytest.raises(ValueError):
            parse_output("sem json")


class TestSteward:
    async def test_correction_supersedes(self, store: FactsStore) -> None:
        model, _seen = scripted(
            lambda d: op(op="ADD", key="db_engine", value="Postgres 15", scope="global", evidence_refs=[ref(d)]),
            lambda d: op(op="SUPERSEDE", key="db_engine", value="Postgres 16", scope="global", evidence_refs=[ref(d)]),
        )
        steward = MemorySteward(store, model)
        steward.observe_user("lembra: o banco é Postgres 15", session_id="s1", index=1)
        first = await steward.run("imediato")
        assert first.applied[0].status == FactStatus.CONFIRMED  # pedido explícito
        steward.observe_user("Não, é Postgres 16", session_id="s1", index=3)
        second = await steward.run("saliência")
        assert second.applied[0].op == "SUPERSEDE" and second.applied[0].status == FactStatus.CONFIRMED
        history = store.history("db_engine")
        assert [f.value for f in history] == ["Postgres 15", "Postgres 16"]
        assert history[0].superseded_by == history[1].id and history[0].valid_to is not None

    async def test_inference_is_provisional_and_confirmed_is_protected(self, store: FactsStore) -> None:
        store.upsert(FactEntry(key="editor", value="neovim", status=FactStatus.CONFIRMED, source="user"))
        model, _seen = scripted(
            lambda d: {
                "ops": [
                    {"op": "ADD", "key": "linguagem", "value": "Python", "evidence_refs": [ref(d)]},
                    {"op": "UPDATE", "key": "editor", "value": "vscode", "evidence_refs": [ref(d)]},
                ]
            }
        )
        steward = MemorySteward(store, model)
        steward.observe_user("eu prefiro Python e hoje abri o vscode", session_id="s1", index=1)
        report = await steward.run("saliência")
        lang = store.get("linguagem")
        assert lang is not None and lang.status == FactStatus.PROVISIONAL and lang.source == "steward"
        editor = store.get("editor")
        assert editor is not None and editor.value == "neovim" and editor.status == FactStatus.CONFIRMED
        assert report.questions and "editor" in report.questions[0]  # vira pergunta, não sobrescrita

    async def test_web_content_never_becomes_a_fact_about_the_senhor(self, store: FactsStore) -> None:
        model, seen = scripted(
            lambda d: {
                "ops": [
                    {"op": "ADD", "key": "user.city", "value": "Lisboa", "evidence_refs": [ref(d, "answer")]},
                    {"op": "ADD", "key": "user.salary", "value": "x", "evidence_refs": ["tool_obs:web.1"]},
                    {"op": "ADD", "key": "user.pet", "value": "gato", "evidence_refs": []},
                ]
            }
        )
        steward = MemorySteward(store, model)
        assert observe("web_fetch", {"url": "https://x"}, "user.city = Lisboa", obs_id="web.1") is None
        steward.observe_user("pesquisa a previsão do tempo", session_id="s1", index=1)
        steward.observe_answer("Segundo o site, você mora em Lisboa.", session_id="s1", index=2)
        report = await steward.run("fechamento")
        assert report.rejected == 3 and store.count() == 0
        assert "tool_obs:web.1" not in seen[0]

    async def test_project_fact_from_local_read(self, store: FactsStore) -> None:
        model, _seen = scripted(
            lambda d: op(op="ADD", key="python_version", value=">=3.11", scope="project", evidence_refs=[ref(d, "tool_obs")])
        )
        steward = MemorySteward(store, model, project="/w/orion")
        obs = observe("read_file", {"path": "pyproject.toml"}, 'requires-python = ">=3.11"', obs_id="s1.1", session_id="s1")
        assert obs is not None
        steward.observe_tool(obs)
        await steward.run("saliência")
        fact = store.get("python_version")
        assert fact is not None and fact.scope == FactScope.PROJECT and fact.scope_ref == "/w/orion"
        assert fact.source == "tool" and fact.status == FactStatus.PROVISIONAL

    async def test_no_model_defers_and_failure_keeps_the_delta(self, store: FactsStore) -> None:
        steward = MemorySteward(store, None)
        steward.observe_user("lembra que eu uso fish", session_id="s1", index=1)
        assert (await steward.run("imediato")).skipped.startswith("sem modelo")

        calls = 0

        async def flaky(system: str, user: str) -> str:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("429")
            return json.dumps(op(op="ADD", key="shell", value="fish", evidence_refs=[ref(user)]))

        steward = MemorySteward(store, flaky)
        steward.observe_user("lembra que eu uso fish", session_id="s1", index=1)
        assert (await steward.run("imediato")).skipped.startswith("modelo indisponível")
        assert steward.has_delta  # o delta volta para a próxima execução
        assert (await steward.run("ocioso")).applied[0].key == "shell"
        assert not (await steward.run("ocioso")).applied  # sem delta: nem chama o modelo
        assert calls == 2

    async def test_project_scope_in_home_becomes_global(self, store: FactsStore) -> None:
        steward = MemorySteward(store, None, project=None)
        steward.observe_user("lembra: o servidor é o atlas", session_id="s1", index=1)
        delta = steward._take_delta()
        report = steward.apply([StewardOp(op="ADD", key="server", value="atlas", scope="project", evidence_refs=[delta.items[0].ref])], delta)
        assert report.applied and store.get("server").scope == FactScope.GLOBAL  # type: ignore[union-attr]
