"""Missões duráveis (ADR-055, v0.5.4 Sprint 2).

Uma missão é objetivo + janela local (``07:00``–``11:00``) + orçamento de requisições + agente +
modo + passos. Cada dia vira uma *execução* (``MissionRun``) em ``~/.orion/missions.db`` com
checkpoint por passo: o daemon pode morrer no passo 30 e, religado dentro da janela, retoma do
primeiro passo não concluído. Fora da janela, nada começa (ocioso = 0 tokens, ADR-022); ao fim da
janela a execução para limpa e o relatório diz o que ficou.

Sem humano: uma ação que precisa do Senhor vira **pendência** (Inbox) e o passo fica
``pending``; a missão segue para o próximo. Aprovada depois, o passo volta à fila com a ação
autorizada (grant exato) e roda na mesma janela ou na próxima.

O runner não conhece a sessão: cada passo passa pela porta :class:`StepPort` (o daemon liga uma
``AgentSession`` com ``origin=mission``; os testes usam um falso).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sqlite3
import threading
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field, field_validator

logger = logging.getLogger(__name__)

StepStatus = Literal["queued", "running", "done", "pending", "failed", "skipped"]
RunStatus = Literal["running", "done", "window_closed", "paused", "budget", "quota", "blocked", "failed"]

#: Teto mínimo do dia (``/api/v1/key``) para a missão ligar (ADR-055/056).
MIN_DAILY_LIMIT = 1000
#: Tentativas de um passo que falhou por erro (não por pendência) antes de desistir no dia.
MAX_STEP_ATTEMPTS = 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS missions (
    id TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    mission_id TEXT NOT NULL,
    day TEXT NOT NULL,
    status TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_runs_mission ON runs(mission_id, day);
"""


def _hhmm(value: str) -> time:
    hours, minutes = value.split(":", 1)
    return time(int(hours), int(minutes))


class Mission(BaseModel):
    """Definição de uma missão (o que roda todo dia na janela)."""

    id: str = Field(default_factory=lambda: f"mis_{uuid.uuid4().hex[:8]}")
    name: str = ""
    goal: str
    window_start: str = "07:00"
    window_end: str = "11:00"
    request_budget: int = Field(default=350, ge=1, le=10_000)
    budget_usd: float = Field(default=0.10, ge=0.0, le=5.0)
    agent: str = "general-purpose"
    mode: str = "auto"
    steps: list[str] = Field(default_factory=list)
    workspace: str
    enabled: bool = True
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("window_start", "window_end")
    @classmethod
    def _check_time(cls, value: str) -> str:
        _hhmm(value)
        return value

    @property
    def title(self) -> str:
        return self.name or self.goal[:60]

    def step_prompts(self) -> list[str]:
        return list(self.steps) or [self.goal]

    def window(self, now_local: datetime) -> tuple[datetime, datetime]:
        """Janela do dia de *now_local* (fim antes do início = atravessa a meia-noite)."""
        start = now_local.replace(hour=_hhmm(self.window_start).hour, minute=_hhmm(self.window_start).minute, second=0, microsecond=0)
        end = now_local.replace(hour=_hhmm(self.window_end).hour, minute=_hhmm(self.window_end).minute, second=0, microsecond=0)
        if end <= start:
            if now_local < end:
                start -= timedelta(days=1)
            else:
                end += timedelta(days=1)
        return start, end

    def in_window(self, now_local: datetime) -> bool:
        start, end = self.window(now_local)
        return start <= now_local < end


class ApprovedAction(BaseModel):
    """Ação que o Senhor aprovou numa pendência (vira grant exato quando o passo volta)."""

    tool: str
    command: str = ""
    path: str = ""


class StepState(BaseModel):
    index: int
    prompt: str
    status: StepStatus = "queued"
    attempts: int = 0
    requests: int = 0
    detail: str = ""
    pending_ids: list[str] = Field(default_factory=list)
    approved: list[ApprovedAction] = Field(default_factory=list)
    started_at: datetime | None = None
    finished_at: datetime | None = None


class MissionRun(BaseModel):
    id: str = Field(default_factory=lambda: f"run_{uuid.uuid4().hex[:8]}")
    mission_id: str
    day: str
    status: RunStatus = "running"
    started_at: datetime
    ended_at: datetime | None = None
    steps: list[StepState] = Field(default_factory=list)
    requests_used: int = 0
    errors: list[str] = Field(default_factory=list)
    checkpoint: dict[str, Any] = Field(default_factory=dict)
    report: str = ""
    reported: bool = False

    def step(self, index: int) -> StepState | None:
        return next((s for s in self.steps if s.index == index), None)

    @property
    def remaining(self) -> list[StepState]:
        return [s for s in self.steps if s.status in ("queued", "running")]

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for s in self.steps:
            out[s.status] = out.get(s.status, 0) + 1
        return out


class MissionStore:
    """``~/.orion/missions.db`` (0600, WAL, SQL parametrizado)."""

    def __init__(self, db_path: Path) -> None:
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        if not self._path.exists():
            os.close(os.open(self._path, os.O_CREAT | os.O_WRONLY, 0o600))
        os.chmod(self._path, 0o600)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self._path), check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)
        self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def save_mission(self, mission: Mission) -> Mission:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO missions (id, data) VALUES (?, ?)", (mission.id, mission.model_dump_json()))
            self._db.commit()
        return mission

    def mission(self, mission_id: str) -> Mission | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM missions WHERE id = ?", (mission_id,)).fetchone()
        return Mission.model_validate_json(row[0]) if row else None

    def missions(self) -> list[Mission]:
        with self._lock:
            rows = self._db.execute("SELECT data FROM missions ORDER BY id").fetchall()
        return [Mission.model_validate_json(r[0]) for r in rows]

    def save_run(self, run: MissionRun) -> MissionRun:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO runs (id, mission_id, day, status, data) VALUES (?, ?, ?, ?, ?)",
                (run.id, run.mission_id, run.day, run.status, run.model_dump_json()),
            )
            self._db.commit()
        return run

    def run(self, run_id: str) -> MissionRun | None:
        with self._lock:
            row = self._db.execute("SELECT data FROM runs WHERE id = ?", (run_id,)).fetchone()
        return MissionRun.model_validate_json(row[0]) if row else None

    def run_for_day(self, mission_id: str, day: str) -> MissionRun | None:
        with self._lock:
            row = self._db.execute(
                "SELECT data FROM runs WHERE mission_id = ? AND day = ? ORDER BY rowid DESC LIMIT 1", (mission_id, day)
            ).fetchone()
        return MissionRun.model_validate_json(row[0]) if row else None

    def runs(self, mission_id: str, limit: int = 20) -> list[MissionRun]:
        with self._lock:
            rows = self._db.execute(
                "SELECT data FROM runs WHERE mission_id = ? ORDER BY rowid DESC LIMIT ?", (mission_id, limit)
            ).fetchall()
        return [MissionRun.model_validate_json(r[0]) for r in rows]

    def interrupted(self) -> list[MissionRun]:
        """Execuções que ficaram ``running`` (crash/suspensão) ou pausadas."""
        with self._lock:
            rows = self._db.execute("SELECT data FROM runs WHERE status IN ('running', 'paused')").fetchall()
        return [MissionRun.model_validate_json(r[0]) for r in rows]


# ── Execução de um passo ──


@dataclass
class StepOutcome:
    """O que a porta devolve depois de rodar um passo."""

    answer: str | None
    pending_ids: list[str] = field(default_factory=list)
    error: str = ""
    quota_exhausted: bool = False
    checkpoint: dict[str, Any] = field(default_factory=dict)


class StepPort(Protocol):
    async def run_step(self, step: StepState) -> StepOutcome: ...

    async def close(self) -> None: ...


StepPortFactory = Callable[[Mission, MissionRun], Awaitable[StepPort]]


def _utcnow() -> datetime:
    return datetime.now(UTC)


class MissionRunner:
    """Roda a execução do dia passo a passo, com checkpoint, janela, cota e interruptor."""

    def __init__(
        self,
        store: MissionStore,
        port_factory: StepPortFactory,
        *,
        report: Callable[[Mission, MissionRun], Awaitable[None]] | None = None,
        used_requests: Callable[[], int] | None = None,
        daily_limit: Callable[[], int | None] | None = None,
        paused: Callable[[], bool] | None = None,
        allow_low_quota: bool = False,
        min_daily_limit: int = MIN_DAILY_LIMIT,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self.store = store
        self._port_factory = port_factory
        self._report = report
        self._used = used_requests or (lambda: 0)
        self._daily_limit = daily_limit or (lambda: None)
        self._paused = paused or (lambda: False)
        self.allow_low_quota = allow_low_quota
        self.min_daily_limit = min_daily_limit
        self._clock = clock
        self._active: dict[str, asyncio.Task[MissionRun]] = {}

    # ── Relógio local ──

    def _local(self) -> datetime:
        return self._clock().astimezone()

    def active(self) -> list[str]:
        return [mid for mid, task in self._active.items() if not task.done()]

    # ── Pré-condições ──

    def precondition(self) -> str | None:
        """Motivo para não ligar, ou None. Teto lido >= 1000 ou opt-in explícito (ADR-055)."""
        if self.allow_low_quota:
            return None
        limit = self._daily_limit()
        if limit is None:
            return "teto diário do OpenRouter ainda não lido (/api/v1/key); a missão não liga"
        if limit < self.min_daily_limit:
            return f"teto diário do OpenRouter é {limit} (< {self.min_daily_limit}); a missão não liga"
        return None

    # ── Disparo ──

    def launch(self, mission: Mission) -> tuple[bool, str]:
        """Começa (ou retoma) a execução de hoje em segundo plano. Devolve (ok, motivo)."""
        if mission.id in self.active():
            return False, "missão já em andamento"
        if not mission.enabled:
            return False, "missão desligada"
        now = self._local()
        if not mission.in_window(now):
            return False, f"fora da janela {mission.window_start}–{mission.window_end}"
        if self._paused():
            return False, "pausado pelo Senhor (/retomar libera)"
        reason = self.precondition()
        if reason:
            return False, reason
        task = asyncio.ensure_future(self.run_today(mission))
        self._active[mission.id] = task
        return True, "missão iniciada"

    async def wait(self, mission_id: str) -> MissionRun | None:
        task = self._active.get(mission_id)
        if task is None:
            return None
        return await task

    async def stop_all(self) -> None:
        for task in list(self._active.values()):
            task.cancel()
        for task in list(self._active.values()):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._active.clear()

    async def pause_all(self) -> list[str]:
        """``/pausar``: corta as missões em curso agora; o passo interrompido volta à fila."""
        ids = self.active()
        for mid in ids:
            self._active[mid].cancel()
        for mid in ids:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._active[mid]
        self._active = {k: v for k, v in self._active.items() if not v.done()}
        for run in self.store.interrupted():
            if run.status != "running":
                continue
            for step in run.steps:
                if step.status == "running":
                    step.status = "queued"
            run.status = "paused"
            mission = self.store.mission(run.mission_id)
            if mission is not None:
                run.report = render_report(mission, run)
            self.store.save_run(run)
        return ids

    def resume_paused(self) -> list[str]:
        """``/retomar``: execuções pausadas de hoje voltam a rodar se ainda há janela."""
        out: list[str] = []
        today = self._local().date().isoformat()
        for run in self.store.interrupted():
            if run.status != "paused":
                continue
            mission = self.store.mission(run.mission_id)
            if mission is None:
                continue
            if run.day != today:
                run.status = "window_closed"
                self.store.save_run(run)
                continue
            run.status = "running"
            self.store.save_run(run)
            ok, _why = self.launch(mission)
            if ok:
                out.append(mission.id)
            else:
                run.status = "paused"
                self.store.save_run(run)
        return out

    def _new_run(self, mission: Mission, day: str) -> MissionRun:
        steps = [StepState(index=i, prompt=p) for i, p in enumerate(mission.step_prompts())]
        carried = self._carry_over(mission, day)
        for extra in carried:
            extra.index = len(steps)
            steps.append(extra)
        return MissionRun(mission_id=mission.id, day=day, started_at=self._clock(), steps=steps)

    def _carry_over(self, mission: Mission, day: str) -> list[StepState]:
        """Passos aprovados de uma execução anterior que não rodaram voltam à fila."""
        out: list[StepState] = []
        for previous in self.store.runs(mission.id, limit=5):
            if previous.day == day:
                continue
            for step in previous.steps:
                if step.status == "queued" and step.approved:
                    out.append(step.model_copy(update={"status": "queued", "attempts": 0, "pending_ids": []}))
                    step.status = "skipped"
                    step.detail = f"levado para {day}"
            self.store.save_run(previous)
        return out

    async def run_today(self, mission: Mission) -> MissionRun:
        day = self._local().date().isoformat()
        run = self.store.run_for_day(mission.id, day)
        if run is None:
            run = self.store.save_run(self._new_run(mission, day))
        elif run.status not in ("running", "paused") and not run.remaining:
            return run  # já fechou hoje e nada voltou aprovado para a fila
        run.status = "running"
        for step in run.steps:
            if step.status == "running":
                step.status = "queued"  # retoma do checkpoint: o passo interrompido roda de novo
        self.store.save_run(run)
        return await self._execute(mission, run)

    async def _execute(self, mission: Mission, run: MissionRun) -> MissionRun:
        port: StepPort | None = None
        base_used = self._used() - run.requests_used
        try:
            port = await self._port_factory(mission, run)
            while True:
                queue = run.remaining
                if not queue:
                    run.status = "done"
                    break
                now = self._local()
                if not mission.in_window(now):
                    run.status = "window_closed"
                    break
                if self._paused():
                    run.status = "paused"
                    break
                if run.requests_used >= mission.request_budget:
                    run.status = "budget"
                    break
                step = queue[0]
                step.status = "running"
                step.attempts += 1
                step.started_at = self._clock()
                self.store.save_run(run)
                before = self._used()
                try:
                    outcome = await port.run_step(step)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - um passo quebrado não derruba a missão
                    logger.exception("missão %s: passo %d falhou", mission.id, step.index)
                    outcome = StepOutcome(answer=None, error=f"{type(exc).__name__}: {exc}")
                after = self._used()
                step.requests += max(0, after - before)
                run.requests_used = max(0, after - base_used)
                step.finished_at = self._clock()
                if outcome.checkpoint:
                    run.checkpoint = outcome.checkpoint
                self._settle(run, step, outcome)
                self.store.save_run(run)
                if outcome.quota_exhausted:
                    run.status = "quota"
                    break
        except asyncio.CancelledError:
            # Daemon parando: o passo em curso fica ``running`` e volta à fila na retomada.
            self.store.save_run(run)
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("missão %s falhou", mission.id)
            run.errors.append(f"{type(exc).__name__}: {exc}"[:300])
            run.status = "failed"
        finally:
            if port is not None:
                with contextlib.suppress(Exception):
                    await port.close()
        run.ended_at = self._clock()
        run.report = render_report(mission, run)
        self.store.save_run(run)
        if self._report is not None and run.status != "paused":
            with contextlib.suppress(Exception):
                await self._report(mission, run)
                run.reported = True
                self.store.save_run(run)
        return run

    @staticmethod
    def _settle(run: MissionRun, step: StepState, outcome: StepOutcome) -> None:
        if outcome.pending_ids:
            step.status = "pending"
            step.pending_ids = list(dict.fromkeys([*step.pending_ids, *outcome.pending_ids]))
            step.detail = (outcome.answer or outcome.error or "")[:500]
            return
        if outcome.quota_exhausted:
            step.status = "queued"  # não foi culpa do passo: tenta na próxima janela
            step.detail = outcome.error[:300]
            return
        if outcome.answer is None:
            step.detail = (outcome.error or "sem resposta")[:500]
            if step.attempts >= MAX_STEP_ATTEMPTS:
                step.status = "failed"
                run.errors.append(f"passo {step.index + 1}: {step.detail[:200]}")
            else:
                step.status = "queued"
                queue = [s for s in run.steps if s is not step]
                run.steps = [*queue, step]  # tenta de novo depois dos outros
            return
        step.status = "done"
        step.detail = outcome.answer[:500]

    # ── Pendências ──

    def resolve_pending(self, pending_id: str, approved: bool, action: ApprovedAction | None) -> MissionRun | None:
        """O Senhor respondeu uma pendência: aprovada, o passo volta à fila com a ação liberada."""
        for mission in self.store.missions():
            for run in self.store.runs(mission.id, limit=7):
                for step in run.steps:
                    if pending_id not in step.pending_ids:
                        continue
                    step.pending_ids = [p for p in step.pending_ids if p != pending_id]
                    if approved and action is not None:
                        step.approved.append(action)
                    if not step.pending_ids and step.status == "pending":
                        if any(a for a in step.approved):
                            step.status = "queued"
                            step.attempts = 0
                            step.detail = "aprovado pelo Senhor: volta à fila"
                        else:
                            step.status = "skipped"
                            step.detail = "negado pelo Senhor"
                    self.store.save_run(run)
                    if step.status == "queued" and mission.id not in self.active():
                        with contextlib.suppress(Exception):
                            self.launch(mission)
                    return run
        return None

    # ── Retomada ──

    async def resume_interrupted(self) -> list[str]:
        """Na partida do daemon: retoma o que estava ``running`` se ainda há janela; senão fecha."""
        out: list[str] = []
        for run in self.store.interrupted():
            mission = self.store.mission(run.mission_id)
            if mission is None:
                continue
            today = self._local().date().isoformat()
            if run.day == today and mission.in_window(self._local()) and run.status == "running":
                ok, _why = self.launch(mission)
                if ok:
                    out.append(mission.id)
                    continue
            if run.status == "running":
                for step in run.steps:
                    if step.status == "running":
                        step.status = "queued"
                run.status = "window_closed"
                run.ended_at = self._clock()
                run.report = render_report(mission, run)
                self.store.save_run(run)
                if self._report is not None:
                    with contextlib.suppress(Exception):
                        await self._report(mission, run)
                        run.reported = True
                        self.store.save_run(run)
        return out


_STATUS_TEXT = {
    "done": "concluída",
    "window_closed": "parou no fim da janela",
    "paused": "pausada pelo Senhor",
    "budget": "orçamento de requisições da missão esgotado",
    "quota": "cota diária de requisições esgotada",
    "blocked": "bloqueada",
    "failed": "falhou",
    "running": "em andamento",
}


def render_report(mission: Mission, run: MissionRun) -> str:
    """Relatório determinístico de fim de janela (sem LLM): feito, pendências, requisições, erros."""
    counts = run.counts()
    lines = [
        f"Missão {mission.title} · {run.day}: {_STATUS_TEXT.get(run.status, run.status)}",
        f"Passos: {counts.get('done', 0)} feitos · {counts.get('pending', 0)} pendentes · "
        f"{len(run.remaining)} na fila · {counts.get('failed', 0)} com erro · {run.requests_used} requisições",
    ]
    done = [s for s in run.steps if s.status == "done"]
    if done:
        lines.append("Feito:")
        lines += [f"- {s.index + 1}. {s.prompt[:70]} ({s.requests} req)" for s in done[:15]]
        if len(done) > 15:
            lines.append(f"- … mais {len(done) - 15}")
    pending = [s for s in run.steps if s.status == "pending"]
    if pending:
        lines.append("Pendências (aguardam o Senhor na Inbox):")
        lines += [f"- {s.index + 1}. {s.prompt[:70]}" for s in pending[:10]]
    left = run.remaining
    if left:
        lines.append("O que ficou:")
        lines += [f"- {s.index + 1}. {s.prompt[:70]}" for s in left[:10]]
    if run.errors:
        lines.append("Erros:")
        lines += [f"- {e[:150]}" for e in run.errors[-5:]]
    return "\n".join(lines)
