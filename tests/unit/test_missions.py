"""Missões duráveis (ADR-055, v0.5.4 Sprint 2, CA-10 e CA-11)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from orion.daemon.missions import (
    ApprovedAction,
    Mission,
    MissionRun,
    MissionRunner,
    MissionStore,
    StepOutcome,
    StepState,
    render_report,
)


class Clock:
    """Relógio em UTC cuja hora local é igual (TZ forçado para UTC no teste)."""

    def __init__(self, hour: int = 7, minute: int = 5) -> None:
        self.now = datetime(2026, 11, 26, hour, minute, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(autouse=True)
def _utc(monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    monkeypatch.setenv("TZ", "UTC")
    time.tzset()


class FakePort:
    """Porta falsa: cada passo devolve o que o roteiro manda; conta as requisições."""

    def __init__(self, script: dict[int, Any] | None = None, *, clock: Clock | None = None, used: list[int] | None = None, advance: timedelta | None = None) -> None:
        self.script = script or {}
        self.ran: list[int] = []
        self.closed = False
        self.clock = clock
        self.used = used if used is not None else [0]
        self.advance = advance
        self.seen_approved: list[list[ApprovedAction]] = []

    async def run_step(self, step: StepState) -> StepOutcome:
        self.ran.append(step.index)
        self.seen_approved.append(list(step.approved))
        self.used[0] += 2
        if self.clock is not None and self.advance is not None:
            self.clock.now += self.advance
        action = self.script.get(step.index)
        if callable(action):
            action = action(step)
        if isinstance(action, StepOutcome):
            return action
        if isinstance(action, Exception):
            raise action
        return StepOutcome(answer=f"ok {step.index}", checkpoint={"model_calls": 2})

    async def close(self) -> None:
        self.closed = True


def make(tmp_path: Path, port: FakePort, clock: Clock, **kw: Any) -> tuple[MissionRunner, MissionStore, list[MissionRun]]:
    store = MissionStore(tmp_path / "missions.db")
    reports: list[MissionRun] = []

    async def factory(mission: Mission, run: MissionRun) -> FakePort:
        return port

    async def report(mission: Mission, run: MissionRun) -> None:
        reports.append(run)

    runner = MissionRunner(
        store,
        factory,
        report=report,
        used_requests=lambda: port.used[0],
        daily_limit=kw.pop("daily_limit", lambda: 1000),
        paused=kw.pop("paused", lambda: False),
        clock=clock,
        **kw,
    )
    return runner, store, reports


def mission(tmp_path: Path, n: int = 3, **kw: Any) -> Mission:
    return Mission(goal="prospectar", steps=[f"passo {i}" for i in range(n)], workspace=str(tmp_path), **kw)


def test_window_and_overnight() -> None:
    m = Mission(goal="g", workspace="/", window_start="07:00", window_end="11:00")
    assert m.in_window(datetime(2026, 11, 26, 7, 0))
    assert not m.in_window(datetime(2026, 11, 26, 11, 0))
    night = Mission(goal="g", workspace="/", window_start="22:00", window_end="02:00")
    assert night.in_window(datetime(2026, 11, 26, 23, 0)) and night.in_window(datetime(2026, 11, 27, 1, 0))
    assert not night.in_window(datetime(2026, 11, 26, 12, 0))
    with pytest.raises(ValueError):
        Mission(goal="g", workspace="/", window_start="7h")
    assert Mission(goal="só objetivo", workspace="/").step_prompts() == ["só objetivo"]


async def test_runs_all_steps_and_reports(tmp_path: Path) -> None:
    clock = Clock()
    port = FakePort()
    runner, store, reports = make(tmp_path, port, clock)
    m = store.save_mission(mission(tmp_path, n=60))
    ok, why = runner.launch(m)
    assert ok, why
    run = await runner.wait(m.id)
    assert run is not None and run.status == "done"
    assert port.ran == list(range(60)) and port.closed
    assert run.requests_used == 120 and all(s.requests == 2 for s in run.steps)
    assert reports and "60 feitos" in reports[0].report
    assert run.checkpoint == {"model_calls": 2}
    ok2, why2 = runner.launch(m)  # o dia já fechou sem nada na fila
    assert ok2
    again = await runner.wait(m.id)
    assert again is not None and again.id == run.id and port.ran == list(range(60))


def test_launch_preconditions(tmp_path: Path) -> None:
    clock = Clock(hour=12)
    runner, store, _ = make(tmp_path, FakePort(), clock)
    m = store.save_mission(mission(tmp_path))
    assert runner.launch(m) == (False, "fora da janela 07:00–11:00")
    clock.now = clock.now.replace(hour=8)
    low, _s, _r = make(tmp_path / "b", FakePort(), clock, daily_limit=lambda: 50)
    ok, why = low.launch(m)
    assert not ok and "50" in why
    unknown, _s, _r = make(tmp_path / "c", FakePort(), clock, daily_limit=lambda: None)
    assert "não lido" in unknown.launch(m)[1]
    opt_in, _s, _r = make(tmp_path / "d", FakePort(), clock, daily_limit=lambda: 50, allow_low_quota=True)
    assert opt_in.precondition() is None
    paused, _s, _r = make(tmp_path / "e", FakePort(), clock, paused=lambda: True)
    assert "pausado" in paused.launch(m)[1]
    off = m.model_copy(update={"enabled": False})
    assert runner.launch(off) == (False, "missão desligada")


async def test_window_end_stops_clean_and_reports_what_is_left(tmp_path: Path) -> None:
    clock = Clock(hour=10, minute=50)
    port = FakePort(clock=clock, advance=timedelta(minutes=4))
    runner, store, reports = make(tmp_path, port, clock)
    m = store.save_mission(mission(tmp_path, n=10))
    runner.launch(m)
    run = await runner.wait(m.id)
    assert run is not None and run.status == "window_closed"
    assert port.ran == [0, 1, 2]
    assert len(run.remaining) == 7
    assert "O que ficou" in run.report and "parou no fim da janela" in reports[0].report


async def test_pending_continues_and_approval_requeues(tmp_path: Path) -> None:
    clock = Clock()
    port = FakePort({1: StepOutcome(answer="feito sem o passo", pending_ids=["msg_1"])})
    runner, store, _ = make(tmp_path, port, clock)
    m = store.save_mission(mission(tmp_path, n=3))
    runner.launch(m)
    run = await runner.wait(m.id)
    assert run is not None and run.status == "done"
    assert [s.status for s in run.steps] == ["done", "pending", "done"]
    assert "Pendências" in run.report
    port.script = {}
    resolved = runner.resolve_pending("msg_1", True, ApprovedAction(tool="run_command", command="python3 x.py"))
    assert resolved is not None
    again = await runner.wait(m.id)
    assert again is not None and again.step(1).status == "done"  # type: ignore[union-attr]
    assert port.ran == [0, 1, 2, 1]
    assert port.seen_approved[-1][0].command == "python3 x.py"


async def test_denied_pending_is_skipped(tmp_path: Path) -> None:
    clock = Clock()
    port = FakePort({0: StepOutcome(answer="x", pending_ids=["msg_a"])})
    runner, store, _ = make(tmp_path, port, clock)
    m = store.save_mission(mission(tmp_path, n=1))
    runner.launch(m)
    await runner.wait(m.id)
    run = runner.resolve_pending("msg_a", False, None)
    assert run is not None and run.steps[0].status == "skipped"
    assert runner.resolve_pending("nada", True, None) is None


async def test_failing_step_retries_then_fails(tmp_path: Path) -> None:
    clock = Clock()
    port = FakePort({0: StepOutcome(answer=None, error="429"), 1: RuntimeError("quebrou")})
    runner, store, _ = make(tmp_path, port, clock)
    m = store.save_mission(mission(tmp_path, n=2))
    runner.launch(m)
    run = await runner.wait(m.id)
    assert run is not None and run.status == "done"
    assert port.ran == [0, 1, 0, 1]
    assert [s.status for s in run.steps] == ["failed", "failed"]
    assert len(run.errors) == 2 and "Erros" in run.report


async def test_budget_and_quota_stop(tmp_path: Path) -> None:
    clock = Clock()
    port = FakePort()
    runner, store, _ = make(tmp_path, port, clock)
    m = store.save_mission(mission(tmp_path, n=10, request_budget=5))
    runner.launch(m)
    run = await runner.wait(m.id)
    assert run is not None and run.status == "budget" and port.ran == [0, 1, 2]

    port2 = FakePort({1: StepOutcome(answer=None, error="cota", quota_exhausted=True)})
    runner2, store2, _ = make(tmp_path / "q", port2, clock)
    m2 = store2.save_mission(mission(tmp_path, n=4))
    runner2.launch(m2)
    run2 = await runner2.wait(m2.id)
    assert run2 is not None and run2.status == "quota"
    assert run2.step(1).status == "queued"  # type: ignore[union-attr]


async def test_crash_resumes_from_checkpoint_inside_window(tmp_path: Path) -> None:
    """CA-11: matar no passo 30 e religar retoma do checkpoint dentro da janela."""
    clock = Clock()
    gate = asyncio.Event()

    def block(step: StepState) -> StepOutcome:
        raise asyncio.CancelledError  # simula o daemon morrendo no meio do passo

    port = FakePort({30: block})
    runner, store, _ = make(tmp_path, port, clock)
    m = store.save_mission(mission(tmp_path, n=60))
    runner.launch(m)
    with pytest.raises(asyncio.CancelledError):
        await runner.wait(m.id)
    gate.set()
    interrupted = store.interrupted()
    assert len(interrupted) == 1 and interrupted[0].step(30).status == "running"  # type: ignore[union-attr]

    port2 = FakePort()
    runner2, _store, reports = make(tmp_path, port2, clock)
    resumed = await runner2.resume_interrupted()
    assert resumed == [m.id]
    run = await runner2.wait(m.id)
    assert run is not None and run.status == "done"
    assert port2.ran == list(range(30, 60))
    assert run.id == interrupted[0].id and reports


async def test_crash_outside_window_closes_and_reports(tmp_path: Path) -> None:
    clock = Clock()
    port = FakePort({2: lambda s: (_ for _ in ()).throw(asyncio.CancelledError())})
    runner, store, _ = make(tmp_path, port, clock)
    m = store.save_mission(mission(tmp_path, n=5))
    runner.launch(m)
    with pytest.raises(asyncio.CancelledError):
        await runner.wait(m.id)
    clock.now = clock.now.replace(hour=13)
    runner2, _s, reports = make(tmp_path, FakePort(), clock)
    assert await runner2.resume_interrupted() == []
    run = store.run_for_day(m.id, "2026-11-26")
    assert run is not None and run.status == "window_closed" and reports
    assert run.step(2).status == "queued"  # type: ignore[union-attr]


async def test_pause_and_resume(tmp_path: Path) -> None:
    clock = Clock()
    paused = {"on": False}
    started = asyncio.Event()
    release = asyncio.Event()

    class SlowPort(FakePort):
        async def run_step(self, step: StepState) -> StepOutcome:
            if step.index == 1:
                started.set()
                await release.wait()
            return await super().run_step(step)

    port = SlowPort()
    runner, store, _ = make(tmp_path, port, clock, paused=lambda: paused["on"])
    m = store.save_mission(mission(tmp_path, n=3))
    runner.launch(m)
    await started.wait()
    paused["on"] = True
    stopped = await runner.pause_all()
    assert stopped == [m.id]
    run = store.run_for_day(m.id, "2026-11-26")
    assert run is not None and run.status == "paused" and run.step(1).status == "queued"  # type: ignore[union-attr]
    assert runner.resume_paused() == []  # ainda pausado: launch recusa
    paused["on"] = False
    release.set()
    assert runner.resume_paused() == [m.id]
    final = await runner.wait(m.id)
    assert final is not None and final.status == "done"


async def test_carry_over_approved_steps_to_next_day(tmp_path: Path) -> None:
    clock = Clock()
    port = FakePort({0: StepOutcome(answer="x", pending_ids=["p0"])})
    runner, store, _ = make(tmp_path, port, clock)
    m = store.save_mission(mission(tmp_path, n=1))
    runner.launch(m)
    await runner.wait(m.id)
    clock.now = clock.now.replace(hour=12)  # janela fechou
    runner.resolve_pending("p0", True, ApprovedAction(tool="run_command", command="echo ok"))
    assert runner.active() == []
    clock.now += timedelta(days=1)
    clock.now = clock.now.replace(hour=7, minute=10)
    port.script = {}
    runner.launch(m)
    run = await runner.wait(m.id)
    assert run is not None and run.day == "2026-11-27"
    assert len(run.steps) == 2 and run.steps[1].approved[0].command == "echo ok"
    assert port.ran[-2:] == [0, 1]


def test_report_render_lists() -> None:
    m = Mission(goal="g", workspace="/", name="Radar")
    run = MissionRun(mission_id=m.id, day="2026-11-26", started_at=datetime.now(UTC), status="failed")
    run.steps = [StepState(index=i, prompt=f"p{i}", status="done") for i in range(20)]
    run.errors = ["boom"]
    text = render_report(m, run)
    assert "Missão Radar" in text and "mais 5" in text and "falhou" in text
