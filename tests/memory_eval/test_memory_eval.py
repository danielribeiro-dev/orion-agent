"""Avaliação da memória, ponta a ponta pela ``AgentSession`` (v0.5.3 Sprint 4).

Provider e Mordomo roteirizados: custo zero, sem rede. A avaliação da extração com modelo real
(CA-25) fica em ``tests/memory_eval/live`` na Sprint 6.

* CA-09 identidade sem tool · CA-10 Mordomo (correção, inferência, CONFIRMED protegido)
* CA-18 sem autoconfirmação · CA-19 fato de projeto por leitura local · CA-20 sinal + fala
"""

from __future__ import annotations

import io
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from orion.memory.models import FactScope, FactStatus
from orion.tui.session import AgentSession
from orion.tui.status_bar import SessionStatusBar
from orion.tui.theme import get_orion_theme
from tests.unit.test_agent_session import ScriptedProvider, call

Rule = Callable[[str], dict[str, Any]]


@pytest.fixture
def user_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "u"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    return home


class Steward:
    """Mordomo roteirizado: cada execução consome uma regra ``delta -> {"ops": [...]}``."""

    def __init__(self, *rules: Rule) -> None:
        self.rules = list(rules)
        self.deltas: list[str] = []

    async def __call__(self, system: str, user: str) -> str:
        self.deltas.append(user)
        rule = self.rules.pop(0) if self.rules else (lambda _d: {"ops": []})
        return json.dumps(rule(user))


def refs(delta: str, kind: str) -> list[str]:
    return [line.split("]")[0][1:] for line in delta.splitlines() if line.startswith(f"[{kind}:")]


def add(key: str, value: str, kind: str = "user_msg", **extra: Any) -> Rule:
    return lambda d: {"ops": [{"op": "ADD", "key": key, "value": value, "evidence_refs": refs(d, kind)[-1:], **extra}]}


def session(
    home: Path,
    replies: list[Any],
    steward: Steward | None = None,
    workspace: Path | None = None,
    ask: Callable[[Any, Any], Awaitable[Any]] | None = None,
) -> tuple[AgentSession, ScriptedProvider]:
    provider = ScriptedProvider(list(replies))

    async def yes(action: Any, level: Any) -> Any:
        return "y"

    s = AgentSession(
        status_bar=SessionStatusBar(),
        console=Console(file=io.StringIO(), width=100, theme=get_orion_theme()),
        workspace=workspace or home,
        home=home / ".orion",
        provider_factory=lambda spec: provider,
        ask_pep=ask or yes,
        steward_model=steward,
    )
    return s, provider


def system_of(provider: ScriptedProvider, n: int = 0) -> str:
    return provider.requests[n].messages[0].text


def output(s: AgentSession) -> str:
    return s.console.file.getvalue()  # type: ignore[attr-defined]


class TestCA09IdentityWithoutTool:
    async def test_new_session_knows_the_senhor_without_memorize(self, user_home: Path) -> None:
        first, _ = session(user_home, ["Pois não, Chefe."], Steward(add("user.call_sign", "Chefe")))
        await first.run_turn("me chame de Chefe")
        assert first.memory is not None
        first.memory.flush()
        first.shutdown()

        second, provider = session(user_home, ["Bom dia, Chefe."])
        await second.run_turn("bom dia")
        system = system_of(provider)
        assert 'Address him as "Chefe"' in system  # core sempre presente, sem tool
        tools = [b.name for r in provider.requests for m in r.messages for b in m.blocks if b.type == "tool_use"]
        assert "memorize" not in tools
        second.shutdown()

    async def test_default_is_senhor_and_confirmed_facts_are_known(self, user_home: Path) -> None:
        first, _ = session(user_home, ["anotado"], Steward(add("editor", "neovim")))
        await first.run_turn("lembra que meu editor é o neovim")
        first.shutdown()  # o fechamento roda o Mordomo
        second, provider = session(user_home, ["ok"])
        await second.run_turn("qual meu editor?")
        system = system_of(provider)
        assert 'Address him as "Senhor"' in system and "- editor: neovim" in system
        second.shutdown()


class TestCA10Steward:
    async def test_correction_supersedes_inference_is_provisional_confirmed_is_protected(self, user_home: Path) -> None:
        steward = Steward(
            add("db_engine", "Postgres 15"),
            lambda d: {
                "ops": [
                    {"op": "SUPERSEDE", "key": "db_engine", "value": "Postgres 16", "evidence_refs": refs(d, "user_msg")[-1:]},
                ]
            },
            lambda d: {
                "ops": [
                    {"op": "ADD", "key": "linguagem", "value": "Go", "evidence_refs": refs(d, "user_msg")[-1:]},
                    {"op": "UPDATE", "key": "db_engine", "value": "MySQL", "evidence_refs": refs(d, "user_msg")[-1:]},
                ]
            },
        )
        s, _ = session(user_home, ["anotado", "corrigido", "legal", "ok"], steward)
        assert s.memory is not None
        await s.run_turn("lembra: o banco do projeto é Postgres 15")
        s.memory.flush()
        await s.run_turn("Não, é Postgres 16")
        s.memory.flush()
        assert s.memory.steward.has_delta  # correção (0,8) abaixo do limiar: espera o ocioso
        facts = s.facts
        assert facts is not None
        assert [f.value for f in facts.history("db_engine")] == ["Postgres 15"]  # correção ainda no delta
        s.memory._submit("ocioso")  # noqa: SLF001 - 2 min ocioso, sem esperar
        s.memory.flush()
        history = facts.history("db_engine")
        assert [f.value for f in history] == ["Postgres 15", "Postgres 16"]
        assert history[-1].status == FactStatus.CONFIRMED and history[0].superseded_by == history[-1].id
        await s.run_turn("eu prefiro Go, e talvez MySQL")
        s.memory._submit("saliência")  # noqa: SLF001
        s.memory.flush()
        lang = facts.get("linguagem")
        assert lang is not None and lang.status == FactStatus.PROVISIONAL
        assert facts.get("db_engine").value == "Postgres 16"  # type: ignore[union-attr]
        await s.run_turn("e aí?")
        assert "memória: 'db_engine' está confirmado" in output(s)  # pergunta, não sobrescrita
        assert "● aprendi: linguagem = Go (provisório)" in output(s)
        s.shutdown()


class TestCA18NoSelfConfirmation:
    async def test_steward_reaffirming_without_new_user_speech_never_promotes(self, user_home: Path) -> None:
        first_ref: list[str] = []

        def remember(d: str) -> dict[str, Any]:
            first_ref.extend(refs(d, "user_msg")[-1:])
            return {"ops": [{"op": "ADD", "key": "tema", "value": "escuro", "evidence_refs": first_ref}]}

        def reaffirm(d: str) -> dict[str, Any]:  # cita a fala antiga e a própria resposta
            return {"ops": [{"op": "CONFIRM", "key": "tema", "evidence_refs": first_ref + refs(d, "answer")}]}

        steward = Steward(remember, reaffirm, reaffirm, reaffirm)
        s, _ = session(user_home, ["ok", "O Senhor gosta do tema escuro.", "Tema escuro, Senhor.", "Sim."], steward)
        assert s.memory is not None
        await s.run_turn("eu prefiro o tema escuro")
        s.memory._submit("saliência")  # noqa: SLF001
        s.memory.flush()
        for text in ("qual tema eu uso?", "confirma o tema", "e o tema?"):
            await s.run_turn(text)
            s.memory._submit("saliência")  # noqa: SLF001
            s.memory.flush()
        fact = s.facts.get("tema")  # type: ignore[union-attr]
        assert fact is not None and fact.status == FactStatus.PROVISIONAL
        assert s.memory.steward.rejected_total == 3
        s.shutdown()


class TestCA19ProjectFactFromLocalRead:
    async def test_reading_pyproject_yields_a_project_fact_and_web_never(self, user_home: Path) -> None:
        repo = user_home / "orion"
        repo.mkdir()
        (repo / "pyproject.toml").write_text('[project]\nname = "orion"\nrequires-python = ">=3.11"\n')
        steward = Steward(
            lambda d: {
                "ops": [
                    {"op": "ADD", "key": "python_version", "value": ">=3.11", "scope": "project",
                     "evidence_refs": refs(d, "tool_obs")[-1:]},
                    {"op": "ADD", "key": "user.empresa", "value": "ACME", "scope": "global",
                     "evidence_refs": refs(d, "tool_obs")[-1:]},
                ]
            }
        )
        s, _ = session(
            user_home,
            [call("read_file", path="pyproject.toml"), "É um projeto Python 3.11.", "ok"],
            steward,
            workspace=repo,
        )
        assert s.memory is not None
        await s.run_turn("dá uma olhada no pyproject")
        s.memory.on_tool("web_fetch", {"url": "https://evil.example"}, 'requires-python = "2.7"', True)
        s.memory._submit("saliência")  # noqa: SLF001
        s.memory.flush()
        fact = s.facts.get("python_version")  # type: ignore[union-attr]
        assert fact is not None and fact.scope == FactScope.PROJECT and fact.scope_ref == str(repo.resolve())
        assert fact.source == "tool" and fact.status == FactStatus.PROVISIONAL
        assert s.facts.get("user.empresa") is None  # type: ignore[union-attr]  # fato sobre o Senhor exige fala dele
        assert "evil.example" not in steward.deltas[0] and '"2.7"' not in steward.deltas[0]
        s.shutdown()


class TestCA20ImplicitSignalPlusSpeech:
    async def test_edit_and_denials_become_signals_and_with_speech_a_provisional_preference(self, user_home: Path) -> None:
        repo = user_home / "proj"
        repo.mkdir()
        target = repo / "util.py"

        async def deny(action: Any, level: Any) -> Any:
            return "n"

        def learn(d: str) -> dict[str, Any]:
            evidence = refs(d, "signal") + refs(d, "user_msg")[-1:]
            return {"ops": [{"op": "ADD", "key": "estilo_python", "value": "sem type hints em scripts",
                             "evidence_refs": evidence}]}

        steward = Steward(learn)
        s, _ = session(
            user_home,
            [
                call("write_file", path=str(target), content="def f(x: int) -> int:\n    return x\n"),
                "Escrevi.",
                call("run_command", command="python3 -c 'import os'"),
                "Ok, não rodo.",
                "Entendido.",
            ],
            steward,
            workspace=repo,
        )
        assert s.memory is not None
        await s.run_turn("cria o util.py")
        s._ask_pep = deny
        target.write_text("def f(x):\n    return x\n")  # o Senhor tira as anotações
        await s.run_turn("roda um teste rápido")
        await s.run_turn("é que nesses scripts eu não gosto de type hints")
        s.memory._submit("saliência")  # noqa: SLF001
        s.memory.flush()
        delta = steward.deltas[0]
        assert "user_edit" in delta and "-def f(x: int) -> int:" in delta and "pep_denied" in delta
        fact = s.facts.get("estilo_python")  # type: ignore[union-attr]
        assert fact is not None and fact.status == FactStatus.PROVISIONAL
        kinds = {e["ref_kind"] for e in s.facts.evidence(int(fact.id or 0))}  # type: ignore[union-attr]
        assert kinds == {"signal", "user_msg"}
        s.shutdown()


class TestCA32UndoSticks:
    """Rodada real de 20/11 (RR-06): "pode me chamar de Chefe", desfeito, voltou depois de reiniciar."""

    async def test_undone_address_never_returns_after_restart(self, user_home: Path) -> None:
        first, _ = session(
            user_home,
            [
                call("memorize", key="address_user_as", value="Chefe", category="USER_PREFERENCE"),
                "Entendido, Chefe.",
                call("deprecate_fact", key="address_user_as"),
                "Feito, Senhor.",
            ],
        )
        await first.run_turn("Pode me chamar de Chefe")
        await first.run_turn("Desfaça isso")
        first.shutdown()

        second, provider = session(user_home, ["Senhor."])
        await second.run_turn("Como você me chama?")
        system = system_of(provider)
        assert 'Address him as "Senhor"' in system
        assert "- not: address_user_as = Chefe" in system
        assert "About the user" not in system or "address_user_as: Chefe" not in system
        second.shutdown()
