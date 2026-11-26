"""Porta de passo da missão sobre uma ``AgentSession`` do daemon (ADR-055).

Uma sessão por execução: ``origin=mission``, sem humano, modo da missão (padrão ``auto``),
teto de USD da execução e pendências entregues à Inbox com botões. Cada passo é um turno (ou um
subagent, se a missão nomeia um agente); o que o PEP mandou para a Inbox no passo volta como
``pending_ids`` e o runner segue para o próximo passo.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from orion.daemon.missions import Mission, MissionRun, StepOutcome, StepState

if TYPE_CHECKING:
    from orion.tui.session import AgentSession

logger = logging.getLogger(__name__)

#: Cria a sessão (o daemon conta as chamadas e liga o sink).
SessionMaker = Callable[[Path], "AgentSession"]
#: Recebe a pendência e o contexto (missão, execução, passo); devolve o id na Inbox.
PendingSink = Callable[[Any, Mission, MissionRun, StepState], Awaitable[str]]


class SessionStepPort:
    def __init__(self, session: AgentSession, mission: Mission, run: MissionRun, pending_sink: PendingSink) -> None:
        self.session = session
        self.mission = mission
        self.run = run
        self._pending_sink = pending_sink
        self._step: StepState | None = None
        self._pending: list[str] = []

    @classmethod
    async def open(
        cls, make_session: SessionMaker, mission: Mission, run: MissionRun, pending_sink: PendingSink
    ) -> SessionStepPort:
        from orion.tui.session import AgentMode

        session = await asyncio.to_thread(make_session, Path(mission.workspace))
        if session.settings.project_needs_trust:
            await asyncio.to_thread(session.shutdown)
            raise RuntimeError("projeto não confiável: a missão não roda aqui")
        try:
            mode = AgentMode(mission.mode)
        except ValueError:
            mode = AgentMode.AUTO
        if mode == AgentMode.PLAN:
            mode = AgentMode.ASK
        session.set_mode(mode)
        session.pep.set_interactive(False)
        if mission.budget_usd > 0:
            spent = session.ledger.spent_by_origin().get("mission", 0.0)
            session.budget.origin_budget_usd["mission"] = spent + mission.budget_usd
        port = cls(session, mission, run, pending_sink)
        session.pep.set_deferral(port._defer)
        return port

    async def _defer(self, pending: Any) -> str:
        assert self._step is not None
        pending_id = await self._pending_sink(pending, self.mission, self.run, self._step)
        if pending_id:
            self._pending.append(pending_id)
        return pending_id

    def _prompt(self, step: StepState) -> str:
        head = f"[Missão {self.mission.title} · passo {step.index + 1}] Objetivo geral: {self.mission.goal}\n\n"
        if step.approved:
            allowed = "; ".join(a.command or a.path for a in step.approved if a.command or a.path)
            head += (
                f"O Senhor aprovou na Inbox exatamente: {allowed}. Rode exatamente isso "
                "(texto idêntico) e continue o passo.\n\n"
            )
        return head + step.prompt

    async def run_step(self, step: StepState) -> StepOutcome:
        self._step = step
        self._pending = []
        session = self.session
        session.last_quota_error = None
        if step.approved:
            session.pep.issue_grant(
                commands=[a.command for a in step.approved if a.command],
                paths=[a.path for a in step.approved if a.path],
                note=f"missão {self.mission.id}: aprovado na Inbox",
            )
        prompt = self._prompt(step)
        error = ""
        if self.mission.agent and self.mission.agent != "general-purpose":
            result = await session.run_subagent(self.mission.agent, prompt, origin="mission")
            answer: str | None = result.summary if result.ok else None
            error = result.error or ("" if result.ok else str(result.status))
        else:
            answer = await session.run_turn(prompt)
            if answer is None:
                error = "turno sem resposta"
        quota = session.last_quota_error
        checkpoint: dict[str, Any] = {}
        cp = session.last_checkpoint
        if cp is not None:
            checkpoint = {
                "model_calls": cp.model_calls,
                "stopped": cp.stopped,
                "last_result": str(cp.last_result)[:300],
                "steps": [f"{'ok' if s.success else 'erro'} {s.tool}: {s.summary}"[:160] for s in cp.steps[-10:]],
            }
        return StepOutcome(
            answer=answer,
            pending_ids=list(self._pending),
            error=quota or error,
            quota_exhausted=quota is not None,
            checkpoint=checkpoint,
        )

    async def close(self) -> None:
        await asyncio.to_thread(self.session.shutdown)
