"""``memorize`` visível e desfazível (Sprint 4.1B, RR-07, CA-33).

Na rodada real, os fatos vieram todos da tool ``memorize`` e nenhum apareceu como ``● aprendi``;
o cartão da tool não mostrava o que foi gravado e o ``u`` não os desfazia.
"""

from __future__ import annotations

from pathlib import Path

from orion.memory.models import FactStatus
from tests.memory_eval.test_memory_eval import output, session, user_home  # noqa: F401 - fixture
from tests.unit.test_agent_session import call


async def test_memorize_shows_learned_line_and_card_details(user_home: Path) -> None:  # noqa: F811
    s, _ = session(
        user_home,
        [call("memorize", key="preferred_editor", value="VS Code", category="USER_PREFERENCE", status="CONFIRMED"),
         "Registrado, Senhor."],
    )
    await s.run_turn("meu editor é o VS Code")
    text = output(s)
    assert "aprendi: preferred_editor = VS Code" in text
    assert "│ preferred_editor = VS Code" in text and "user_preference · global · confirmed" in text
    s.shutdown()


async def test_u_undoes_a_fact_from_the_tool(user_home: Path) -> None:  # noqa: F811
    s, _ = session(
        user_home,
        [call("memorize", key="address_user_as", value="Chefe", category="USER_PREFERENCE", status="CONFIRMED"), "Entendido, Chefe."],
    )
    await s.run_turn("pode me chamar de Chefe")
    assert s.undo_learned() == "Esquecido: address_user_as = Chefe"
    assert s.facts is not None
    head = s.facts.history("address_user_as")[-1]
    assert head.status == FactStatus.DEPRECATED and head.source == "user"
    assert s.undo_learned() == "Nada aprendido para desfazer."
    s.shutdown()


async def test_deprecate_fact_shows_forgot_line(user_home: Path) -> None:  # noqa: F811
    s, _ = session(
        user_home,
        [call("memorize", key="editors", value="Neovim", category="USER_PREFERENCE", status="CONFIRMED"), "ok",
         call("deprecate_fact", key="editors"), "Feito."],
    )
    await s.run_turn("eu uso Neovim")
    await s.run_turn("não uso Neovim, esquece")
    assert "esqueci: editors" in output(s)
    s.shutdown()
