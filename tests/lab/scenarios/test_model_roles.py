"""Função sem modelo aparece na barra (ADR-053, Sprint 4.1A, CA-31).

Com ``models.billing = "free"`` e só a chave Anthropic, Mordomo e classificador não têm nenhum
candidato ``:free`` utilizável: a barra mostra ``memória ✖`` e ``classificador ✖`` desde a partida,
em qualquer largura, e o ``/doctor`` explica o motivo (``sem chave``).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROLES_ON = {"ORION_CLASSIFIER_MODEL": "1", "ORION_STEWARD_MODEL": "1"}


def _free_billing(tmp_path: Path) -> None:
    home = tmp_path / "home" / ".orion"
    home.mkdir(parents=True, exist_ok=True)
    (home / "settings.json").write_text(json.dumps({"models": {"billing": "free"}}), encoding="utf-8")


@pytest.mark.parametrize("cols", [110, 60])
def test_roles_without_model_show_in_the_status_bar(open_lab, tmp_path: Path, cols: int) -> None:  # type: ignore[no-untyped-def]
    _free_billing(tmp_path)
    lab = open_lab(cols=cols, env=ROLES_ON)
    screen = lab.screen_text()
    assert "memória ✖" in screen and "classificador ✖" in screen, screen


def test_doctor_explains_the_missing_key(open_lab, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    _free_billing(tmp_path)
    lab = open_lab(cols=160, rows=60, env=ROLES_ON)
    lab.submit("/doctor")
    assert lab.wait_for("Mordomo \\(memory\\)", 20, history=True), lab.screen_text()
    history = lab.history_text()
    assert "gemma-4-31b-it:free (sem chave)" in history, history[-3000:]


def test_paid_default_with_anthropic_key_has_no_marker(open_lab) -> None:  # type: ignore[no-untyped-def]
    lab = open_lab(env=ROLES_ON)
    screen = lab.screen_text()
    assert "✖" not in screen.split("❯")[-1], screen
