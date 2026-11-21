"""Thread com contexto (Sprint 4.1B, RR-08, CA-34).

Na rodada real, um terminal novo aberto no repo criou uma thread vazia: o modelo negou o ``mkdir``
da daily e inventou um histórico. Agora a TUI num repo retoma a thread recente do workspace ou nasce
com a semente "Contexto da daily" (até 300 tokens, sem LLM).
"""

from __future__ import annotations

from pathlib import Path

from orion.gateway.models import LLMMessage, MessageRole
from orion.sessions.navigator import DAILY_SEED_TOKENS, daily_turn_digest
from tests.unit.test_daily import Clock, clock, make_session  # noqa: F401 - fixture
from tests.unit.test_session_branch import user_home  # noqa: F401 - fixture


def _repo(home: Path) -> Path:
    repo = home / "orion-teste"
    repo.mkdir(exist_ok=True)
    return repo


async def _daily_with_turns(home: Path) -> None:
    daily = make_session(home, replies=["Pasta criada.\nDetalhes.", "391"])
    await daily.run_turn("crie a pasta orion-teste com mkdir")
    await daily.run_turn("quanto é 17 vezes 23?")
    daily.shutdown()


async def test_new_thread_is_seeded_with_the_daily(user_home: Path, clock: Clock) -> None:  # noqa: F811
    await _daily_with_turns(user_home)
    thread = make_session(user_home, workspace=_repo(user_home), workspace_thread=True, replies=["Sim, o mkdir."])
    assert thread.session_kind == "thread" and thread.daily_id == "daily-2026-11-16"
    assert thread.session_notice == "thread de orion-teste · daily 16/11 · /resume daily volta"
    seed = thread.history[0].text
    assert "Contexto da Daily 16/11/2026" in seed and "(contexto, não é um pedido)" in seed
    assert seed.index("17 vezes 23") < seed.index("mkdir")  # mais recente primeiro
    assert "→ Pasta criada." in seed and "Detalhes" not in seed  # só a primeira linha da resposta
    assert len(seed) <= DAILY_SEED_TOKENS * 4 + 200
    await thread.run_turn("o que estávamos fazendo?")
    record = thread.session_index.get(thread.session_id)
    assert record is not None and record.workspace == str(_repo(user_home))
    thread.shutdown()


async def test_reopening_within_the_window_resumes_the_thread(user_home: Path, clock: Clock) -> None:  # noqa: F811
    await _daily_with_turns(user_home)
    first = make_session(user_home, workspace=_repo(user_home), workspace_thread=True, replies=["ok"])
    await first.run_turn("liste os arquivos")
    first.shutdown()
    clock.set(2026, 11, 16, 15, 0)  # 5 h depois: dentro da janela de 6 h
    second = make_session(user_home, workspace=_repo(user_home), workspace_thread=True)
    assert second.session_id == first.session_id
    assert second.session_notice.startswith("thread de orion-teste retomada · 1 pedido(s)")
    assert any(m.text == "liste os arquivos" for m in second.history)
    second.shutdown()
    clock.set(2026, 11, 16, 22, 0)  # 12 h depois: thread nova, com a semente
    third = make_session(user_home, workspace=_repo(user_home), workspace_thread=True)
    assert third.session_id != first.session_id and "Contexto da Daily" in third.history[0].text
    third.shutdown()


async def test_new_flag_and_zero_hours_skip_the_resume(user_home: Path, clock: Clock) -> None:  # noqa: F811
    await _daily_with_turns(user_home)
    first = make_session(user_home, workspace=_repo(user_home), workspace_thread=True, replies=["ok"])
    await first.run_turn("oi")
    first.shutdown()
    fresh = make_session(user_home, workspace=_repo(user_home), workspace_thread=True, new_thread=True)
    assert fresh.session_id != first.session_id
    fresh.shutdown()


def test_without_a_daily_nothing_changes_and_nothing_is_created(user_home: Path, clock: Clock) -> None:  # noqa: F811
    session = make_session(user_home, workspace=_repo(user_home), workspace_thread=True)
    assert session.history == [] and session.session_notice == ""
    assert session.session_index.get("daily-2026-11-16") is None
    session.shutdown()


def test_library_sessions_never_attach(user_home: Path, clock: Clock) -> None:  # noqa: F811
    session = make_session(user_home, workspace=_repo(user_home))  # testes, lab e daemon: sem retomada
    assert session.history == []
    session.shutdown()


def test_digest_skips_context_seeds() -> None:
    history = [
        LLMMessage(role=MessageRole.USER, content="Resumo da daily anterior (contexto, não é um pedido):\nx"),
        LLMMessage(role=MessageRole.ASSISTANT, content="Entendido."),
        LLMMessage(role=MessageRole.USER, content="pedido real"),
        LLMMessage(role=MessageRole.ASSISTANT, content="\n  resposta\nresto"),
    ]
    assert daily_turn_digest(history) == [("pedido real", "resposta")]
