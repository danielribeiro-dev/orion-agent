"""Evidência ancorada: sem autoconfirmação (v0.5.3 Sprint 4, ADR-050 §8, CA-18)."""

from __future__ import annotations

from pathlib import Path

import pytest

from orion.memory.facts_store import FactsStore
from orion.memory.models import FactStatus
from orion.memory.steward import MemorySteward, StewardOp


@pytest.fixture
def store(tmp_path: Path) -> FactsStore:
    s = FactsStore(tmp_path / "facts.db")
    s.initialize()
    yield s
    s.close()


def say(steward: MemorySteward, text: str, session: str, index: int) -> str:
    return steward.observe_user(text, session_id=session, index=index).ref


def apply(steward: MemorySteward, *ops: StewardOp):  # type: ignore[no-untyped-def]
    delta = steward._take_delta()
    return steward.apply(list(ops), delta)


class TestAnchoredEvidence:
    def test_op_without_ref_or_with_invented_ref_is_discarded(self, store: FactsStore) -> None:
        steward = MemorySteward(store, None)
        say(steward, "eu prefiro respostas curtas", "s1", 1)
        report = apply(
            steward,
            StewardOp(op="ADD", key="estilo", value="curto"),
            StewardOp(op="ADD", key="estilo", value="curto", evidence_refs=["user_msg:s1.999"]),
            StewardOp(op="ADD", key="estilo", value="curto", evidence_refs=["user_msg:outra.1"]),
        )
        assert report.rejected == 3 and store.count() == 0

    def test_signal_alone_never_suffices_and_reinforces_with_a_user_msg(self, store: FactsStore) -> None:
        signals = [type("S", (), {"id": 7, "ref": "signal:7", "session_id": "s1", "render": lambda self: "[signal:7] pep_denied: rm"})()]
        steward = MemorySteward(store, None, signals=lambda last: [s for s in signals if s.id > last])  # type: ignore[arg-type,misc]
        say(steward, "sei lá", "s1", 1)
        delta = steward._take_delta()
        only_signal = steward.apply([StewardOp(op="ADD", key="cauteloso", value="sim", evidence_refs=["signal:7"])], delta)
        assert only_signal.rejected == 1
        with_user = steward.apply(
            [StewardOp(op="ADD", key="cauteloso", value="sim", evidence_refs=["signal:7", delta.items[0].ref])], delta
        )
        fact = store.get("cauteloso")
        assert with_user.applied and fact is not None and fact.status == FactStatus.PROVISIONAL
        kinds = {e["ref_kind"] for e in store.evidence(int(fact.id or 0))}
        assert kinds == {"user_msg", "signal"}

    def test_reaffirming_without_new_user_evidence_does_not_promote(self, store: FactsStore) -> None:
        steward = MemorySteward(store, None)
        first = say(steward, "eu prefiro tabs", "s1", 1)
        apply(steward, StewardOp(op="ADD", key="indent", value="tabs", evidence_refs=[first]))
        fid = int(store.get("indent").id or 0)  # type: ignore[union-attr]
        for _ in range(5):  # o Mordomo "reafirma" sem fala nova: refs antigas não estão no delta
            steward.observe_answer("o Senhor usa tabs", session_id="s1", index=2)
            report = apply(steward, StewardOp(op="CONFIRM", key="indent", evidence_refs=[first]))
            assert report.rejected == 1
        assert store.get_by_id(fid).status == FactStatus.PROVISIONAL  # type: ignore[union-attr]

    def test_promotion_only_with_user_msgs_in_three_distinct_sessions(self, store: FactsStore) -> None:
        steward = MemorySteward(store, None)
        apply(steward, StewardOp(op="ADD", key="indent", value="tabs", evidence_refs=[say(steward, "eu prefiro tabs", "s1", 1)]))
        apply(steward, StewardOp(op="CONFIRM", key="indent", evidence_refs=[say(steward, "tabs, como sempre", "s1", 5)]))
        apply(steward, StewardOp(op="CONFIRM", key="indent", evidence_refs=[say(steward, "prefiro tabs mesmo", "s2", 1)]))
        assert store.get("indent").status == FactStatus.PROVISIONAL  # type: ignore[union-attr]  # 2 sessões
        report = apply(steward, StewardOp(op="UPDATE", key="indent", value="tabs", evidence_refs=[say(steward, "uso tabs", "s3", 1)]))
        fact = store.get("indent")
        assert fact is not None and fact.status == FactStatus.CONFIRMED and report.applied[0].op == "CONFIRM"
        assert store.user_sessions(int(fact.id or 0)) == 3

    def test_explicit_request_confirms_at_once(self, store: FactsStore) -> None:
        steward = MemorySteward(store, None)
        report = apply(steward, StewardOp(op="ADD", key="user.call_sign", value="Chefe", evidence_refs=[say(steward, "me chame de Chefe", "s1", 1)]))
        assert report.applied[0].status == FactStatus.CONFIRMED and store.get("user.call_sign").source == "user"  # type: ignore[union-attr]

    def test_user_undo_blocks_relearning_by_inference(self, store: FactsStore) -> None:
        steward = MemorySteward(store, None)
        apply(steward, StewardOp(op="ADD", key="time", value="Flamengo", evidence_refs=[say(steward, "eu gosto do Flamengo", "s1", 1)]))
        fact = store.get("time")
        assert fact is not None and store.deprecate_id(int(fact.id or 0), source="user")
        report = apply(steward, StewardOp(op="ADD", key="time", value="Flamengo", evidence_refs=[say(steward, "vi o jogo do Flamengo", "s2", 1)]))
        assert report.rejected == 1 and store.get("time").status == FactStatus.DEPRECATED  # type: ignore[union-attr]
