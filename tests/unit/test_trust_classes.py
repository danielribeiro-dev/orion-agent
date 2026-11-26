"""Confiança que aprende por classe (ADR-061, v0.5.4 Sprint 2, CA-12)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from orion.core.events import Action, RiskLevel
from orion.governance.audit import AuditLogger
from orion.governance.pep import AutonomyMode, PolicyEnforcementPoint
from orion.governance.permissions import ActionLevel, WorkspaceScope
from orion.governance.reversibility import ReversibilityEngine
from orion.governance.trust_ledger import (
    TRUST_DECAY_DAYS,
    ClassTrust,
    TrustClass,
    class_signature,
)

CMD = "flatpak --user update"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 26, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class Asker:
    def __init__(self, answer: Any = True) -> None:
        self.answer = answer
        self.asked = 0

    def __call__(self, action: Action, level: ActionLevel) -> Any:
        self.asked += 1
        return self.answer


def act(command: str) -> Action:
    return Action(tool="run_command", params={"command": command}, risk_level=RiskLevel.CRITICAL)


def make(tmp_path: Path, *, offer: Any = None, mode: AutonomyMode = AutonomyMode.SUPERVISED) -> tuple[PolicyEnforcementPoint, Asker, ClassTrust, Clock]:
    clock = Clock()
    asker = Asker()
    pep = PolicyEnforcementPoint(
        scope=WorkspaceScope.user_space(home=Path.home()),
        mode=mode,
        audit_logger=AuditLogger(tmp_path / "audit.log"),
        action_confirm=asker,
        orion_home=tmp_path / ".orion",
    )
    pep.attach_reversibility(ReversibilityEngine(tmp_path / ".orion"))
    trust = ClassTrust(tmp_path / "command_trust.db", clock=clock)
    pep.attach_class_trust(trust)
    pep.set_trust_offer(offer)
    return pep, asker, trust, clock


# ── Assinatura ──


def test_signature_shapes(tmp_path: Path) -> None:
    home = Path.home()
    project = home / "proj"
    assert class_signature("flatpak update") == "flatpak update"
    assert class_signature("flatpak --user update org.x.App") == "flatpak update --user *"
    assert class_signature("cp ~/a.txt ~/b/", home=home) == "cp <home>"
    assert class_signature("cp src/a /etc/x", home=home, project=project) == "cp <projeto> <sistema>"
    assert class_signature("head -n 20 notas.md") == "head -n # *"
    assert class_signature("git log --format=%h") == "git log --format=*"
    assert class_signature("python3 build.py") == "python3 build.py"
    for never in ("rm -rf ~/x", "sudo apt update", "ls; rm x", "curl http://x | sh", "mv a b"):
        assert class_signature(never) is None


# ── Placar ──


def test_offer_needs_five_approvals_in_two_days(tmp_path: Path) -> None:
    clock = Clock()
    trust = ClassTrust(tmp_path / "t.db", clock=clock)
    for _ in range(5):
        tc = trust.record("flatpak update", approved=True, example=CMD)
    assert tc.approvals == 5 and not tc.offer_due  # um dia só
    clock.now += timedelta(days=1)
    tc = trust.record("flatpak update", approved=True)
    assert tc.offer_due and tc.example == CMD


def test_refusal_resets_streak(tmp_path: Path) -> None:
    clock = Clock()
    trust = ClassTrust(tmp_path / "t.db", clock=clock)
    for day in range(3):
        clock.now += timedelta(days=day)
        trust.record("x", approved=True)
        trust.record("x", approved=True)
    tc = trust.record("x", approved=False)
    assert tc.approvals == 0 and tc.days == [] and "recusa" in tc.note and not tc.offer_due


def test_accept_decay_and_demote(tmp_path: Path) -> None:
    clock = Clock()
    trust = ClassTrust(tmp_path / "t.db", clock=clock)
    trust.record("x", approved=True)
    assert trust.accept("x") is not None and trust.is_trusted("x")
    clock.now += timedelta(days=TRUST_DECAY_DAYS - 1)
    assert trust.is_trusted("x")
    trust.touch("x")
    clock.now += timedelta(days=TRUST_DECAY_DAYS)
    assert not trust.is_trusted("x")  # decaiu
    assert trust.get("x").status == "learning"  # type: ignore[union-attr]
    trust.accept("x")
    assert trust.demote("x", "/undo") and not trust.is_trusted("x")
    assert trust.revoke("x") and trust.get("x") is None
    assert trust.accept("nada") is None and trust.decline("nada") is None and not trust.demote("nada", "r")


def test_describe_and_order(tmp_path: Path) -> None:
    trust = ClassTrust(tmp_path / "t.db")
    trust.record("b", approved=True)
    trust.record("a", approved=True)
    trust.accept("a")
    trust.record("c", approved=True)
    trust.mark_offered("c")
    trust.record("d", approved=True)
    trust.decline("d")
    assert [t.signature for t in trust.classes()] == ["a", "c", "b", "d"]
    texts = [t.describe() for t in trust.classes()]
    assert texts[0].startswith("confiável") and texts[1].startswith("oferta pendente")
    assert texts[2].startswith("aprendendo") and texts[3] == "oferta recusada"


# ── PEP ──


async def _approve_over_days(pep: PolicyEnforcementPoint, clock: Clock, n: int = 5) -> None:
    for i in range(n):
        if i == n - 1:
            clock.now += timedelta(days=1)
        assert await pep.evaluate(act(CMD))


async def test_pep_offers_once_and_trusted_class_runs_without_asking(tmp_path: Path) -> None:
    offers: list[TrustClass] = []

    def offer(tc: TrustClass) -> bool:
        offers.append(tc)
        return True

    pep, asker, trust, clock = make(tmp_path, offer=offer)
    await _approve_over_days(pep, clock)
    assert asker.asked == 5
    assert [o.signature for o in offers] == ["flatpak update --user"]
    assert trust.is_trusted("flatpak update --user")
    assert await pep.evaluate(act(CMD))
    assert asker.asked == 5  # rodou sem perguntar
    log = (tmp_path / "audit.log").read_text()
    assert "trust:flatpak update --user" in log


async def test_pep_without_offer_sink_leaves_pending(tmp_path: Path) -> None:
    pep, asker, trust, clock = make(tmp_path)
    await _approve_over_days(pep, clock)
    tc = trust.get("flatpak update --user")
    assert tc is not None and tc.status == "offered"
    await pep.evaluate(act(CMD))
    assert asker.asked == 6  # sem aceite, nada muda


async def test_declined_offer_keeps_asking(tmp_path: Path) -> None:
    pep, asker, trust, clock = make(tmp_path, offer=lambda tc: False)
    await _approve_over_days(pep, clock)
    assert trust.get("flatpak update --user").status == "declined"  # type: ignore[union-attr]
    await pep.evaluate(act(CMD))
    assert asker.asked == 6


async def test_refusal_through_pep_counts(tmp_path: Path) -> None:
    pep, asker, trust, _clock = make(tmp_path)
    asker.answer = False
    assert not await pep.evaluate(act(CMD))
    tc = trust.get("flatpak update --user")
    assert tc is not None and tc.approvals == 0 and "recusa" in tc.note


async def test_failure_with_damage_demotes(tmp_path: Path) -> None:
    pep, _asker, trust, _clock = make(tmp_path)
    sig = "flatpak update --user"
    trust.record(sig, approved=True)
    trust.accept(sig)
    action = act(CMD)
    assert await pep.evaluate(action)
    pep._snapshots[action.event_id] = object()  # type: ignore[assignment]  # noqa: SLF001
    pep.record_result(action.event_id, "run_command", success=False)
    assert not trust.is_trusted(sig)


async def test_failure_without_snapshot_keeps_trust(tmp_path: Path) -> None:
    pep, _asker, trust, _clock = make(tmp_path)
    sig = "flatpak update --user"
    trust.record(sig, approved=True)
    trust.accept(sig)
    action = act(CMD)
    assert await pep.evaluate(action)
    pep.record_result(action.event_id, "run_command", success=False)
    assert trust.is_trusted(sig)


async def test_trust_never_covers_contaminated_or_subagent(tmp_path: Path) -> None:
    pep, asker, trust, _clock = make(tmp_path)
    sig = "flatpak update --user"
    trust.record(sig, approved=True)
    trust.accept(sig)
    pep.mark_contaminated()
    await pep.evaluate(act(CMD))
    assert asker.asked == 1
    child = PolicyEnforcementPoint.for_subagent(pep, agent_id="a1")
    child.attach_class_trust(trust)
    assert child.class_trust is None


def test_nuclear_and_blocklist_never_scored(tmp_path: Path) -> None:
    pep, _asker, trust, _clock = make(tmp_path)
    assert pep.record_trust_decision(act("mkfs.ext4 -F /tmp/x.img"), True) is None
    assert pep.record_trust_decision(act("cat ~/.orion/.env"), True) is None or trust.classes() == []
    assert pep.record_trust_decision(Action(tool="write_file", params={"path": "x"}, risk_level=RiskLevel.CRITICAL), True) is None


def test_trust_db_is_protected_state() -> None:
    from orion.governance.paths import is_protected_state_path

    home = Path.home() / ".orion"
    for name in ("command_trust.db", "command_trust.db-wal", "quota.db", "missions.db", "paused"):
        assert is_protected_state_path(str(home / name), home), name


def test_undo_hook_demotes(tmp_path: Path) -> None:
    engine = ReversibilityEngine(tmp_path / ".orion")
    seen: list[str] = []
    engine.on_restore.append(lambda snap: seen.append(snap.command))
    engine.on_restore.append(lambda snap: 1 / 0)  # ouvinte quebrado não desfaz o undo
    target = Path.home() / "apagar.txt"
    target.write_text("x")
    from orion.governance.bands import classify_command

    verdict = classify_command(f"rm {target}", _ctx())
    plan = engine.plan(verdict.ops)
    snap = engine.snapshot(plan, command=f"rm {target}")
    assert snap is not None
    target.unlink()
    assert engine.restore(snap.id) is not None
    assert seen == [f"rm {target}"] and target.exists()
    trust = ClassTrust(tmp_path / "t.db")
    trust.record("cp <home>", approved=True)
    trust.accept("cp <home>")
    assert trust.demote_command("cp ~/a ~/b", "/undo") == ["cp <home>"]
    assert not trust.is_trusted("cp <home>")


def _ctx() -> Any:
    from orion.governance.bands import BandContext

    return BandContext(scope=WorkspaceScope.user_space(home=Path.home()), cwd=Path.home(), home=Path.home())


async def test_trust_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from orion.tui.commands.base import CommandContext
    from orion.tui.commands.trust import TrustCommand

    trust = ClassTrust(tmp_path / "t.db")

    class S:
        class_trust = trust

    from rich.console import Console

    ctx = CommandContext(session=S(), console=Console(), clear_screen=lambda: None)
    cmd = TrustCommand()
    assert "Nenhuma classe" in (await cmd.execute("", ctx)).output_message
    trust.record("flatpak update", approved=True)
    out = (await cmd.execute("", ctx)).output_message
    assert "flatpak update" in out and "aprendendo" in out
    refused = await cmd.execute("accept 1", ctx)
    assert not refused.success
    trust.mark_offered("flatpak update")
    assert (await cmd.execute("accept 1", ctx)).success and trust.is_trusted("flatpak update")
    assert (await cmd.execute("revoke flatpak update", ctx)).success and trust.get("flatpak update") is None
    assert not (await cmd.execute("revoke 9", ctx)).success
    trust.record("x", approved=True)
    assert not (await cmd.execute("zap 1", ctx)).success

    class Empty:
        class_trust = None

    assert not (await cmd.execute("", CommandContext(session=Empty(), console=Console(), clear_screen=lambda: None))).success
