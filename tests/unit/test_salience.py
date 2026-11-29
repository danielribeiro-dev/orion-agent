"""Detector de saliência determinístico (v0.5.3 Sprint 4, ADR-050)."""

from __future__ import annotations

import pytest

from orion.memory.salience import SalienceAccumulator, SalienceDetector


@pytest.mark.parametrize(
    "text",
    ["lembra que eu uso neovim", "anota: reunião às 10h", "a partir de agora responda curto",
     "sempre que eu disser deploy, rode os testes", "me chame de Chefe", "Remember this", "nao esquece disso"],
)
def test_explicit_requests_fire_immediately(text: str) -> None:
    result = SalienceDetector().score(text)
    assert result.immediate and "explicit" in result.reasons


@pytest.mark.parametrize("text", ["Não, é Postgres 16", "na verdade o banco é MySQL", "tá errado, é a v2"])
def test_corrections_score(text: str) -> None:
    result = SalienceDetector().score(text)
    assert "correction" in result.reasons and not result.immediate


@pytest.mark.parametrize("text", ["eu prefiro respostas curtas", "vamos usar o Ruff", "nunca use tabelas", "decidimos por Postgres"])
def test_preferences_and_decisions(text: str) -> None:
    assert "preference" in SalienceDetector().score(text).reasons


@pytest.mark.parametrize("text", ["oi", "roda os testes", "qual a previsão do tempo?", ""])
def test_small_talk_is_zero(text: str) -> None:
    assert SalienceDetector().score(text).score == 0


def test_entities_are_capped_and_similarity_is_optional() -> None:
    many = "olha /a/b/c.py /d/e/f.py /g/h/i.py /j/k/l.py v1.2 v3.4"
    assert SalienceDetector().score(many).score == pytest.approx(0.3)
    boom = SalienceDetector(similarity=lambda _t: (_ for _ in ()).throw(RuntimeError("sem modelo")))
    assert boom.score("oi").score == 0  # embeddings ausentes: só as regras
    semantic = SalienceDetector(similarity=lambda _t: 0.9).score("algo parecido com preferência")
    assert "semantic" in semantic.reasons


def test_accumulator_triggers_on_threshold_immediate_or_eight_turns() -> None:
    acc = SalienceAccumulator(threshold=1.0)
    acc.add("eu prefiro respostas curtas")
    assert not acc.due and acc.pending
    acc.add("vamos usar o Ruff")
    assert acc.due  # 0,5 + 0,6 >= 1,0
    acc.reset()
    acc.add("me chame de Chefe")
    assert acc.due and acc.immediate
    acc.reset()
    acc.add("o arquivo é /a/b.py")
    for _ in range(6):
        acc.add("ok")
    assert not acc.due
    acc.add("segue")
    assert acc.due  # 8 turnos com alguma saliência
    acc.reset()
    for _ in range(8):
        acc.add("ok")
    assert not acc.due and not acc.pending
