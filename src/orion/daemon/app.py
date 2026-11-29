"""O daemon do ORION: o corpo permanente; a sessão é o cérebro (ADR-032, ADR-035, ADR-036).

Composição, de baixo para cima:

1. **Arranque escalonado:** sonda o hardware, escolhe o perfil (``minimal|standard|full``), sobe
   o IPC (essencial) e espera a máquina estabilizar, com teto, antes do resto.
2. **Componentes:** IPC, scheduler e auditoria são essenciais e nunca dormem. A sessão do daemon
   (cara) e o Telegram carregam sob demanda e dormem sob pressão (``PressureMonitor``).
3. **Agenda:** ``SchedulerRunner`` dorme até o próximo vencimento. Cada disparo abre uma sessão
   LIMPA, headless e não interativa, com ``origin=cron`` e autonomia ``min(configurada, do
   agendamento)``: perguntas do PEP viram negação, nuclear inclusive (ADR-022, ADR-028).
4. **Saída:** tudo passa pela política de presença (regras da memória) e pelo roteador
   (cliente anexado > notificação nativa > Telegram), com Inbox de pendências.

Em idle, nada aqui chama o provider: os laços só dormem em ``sleep``/``accept``. O medidor
:attr:`OrionDaemon.provider_calls` conta toda chamada (ADR-022, prova em teste).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from orion import __version__
from orion.agents.loops import DeterministicTriage
from orion.agents.models import AgentEventEnvelope, TriageContext, TriageDecision
from orion.daemon import ipc
from orion.daemon.jobs import JobSupervisor
from orion.daemon.mission_port import SessionStepPort
from orion.daemon.missions import (
    ApprovedAction,
    Mission,
    MissionRun,
    MissionRunner,
    MissionStore,
    StepState,
)
from orion.daemon.pressure import PressureMonitor, PressureSample, default_sampler
from orion.daemon.probe import (
    PROFILE_COMPONENTS,
    BootProfile,
    HardwareProbe,
    StabilizeResult,
    choose_profile,
    wait_until_stable,
)
from orion.daemon.server import Connection, IpcServer
from orion.daemon.sleepable import (
    ComponentNotAllowed,
    ComponentRegistry,
    FunctionComponent,
    Sleepable,
)
from orion.governance.pause import PauseSwitch
from orion.notify.desktop import DesktopNotifier
from orion.notify.inbox import Inbox
from orion.notify.models import Delivery, NotifyAction, OutgoingMessage
from orion.notify.router import OutputRouter
from orion.notify.telegram import IncomingText, TelegramNotifier, load_telegram_token
from orion.presence.activity import ActivityLog
from orion.presence.policy import PresencePolicy
from orion.presence.rules import PresenceRule, PresenceRuleStore
from orion.scheduler.runner import FireOutcome, SchedulerRunner
from orion.scheduler.store import Schedule, SchedulerLock, ScheduleStore
from orion.settings.models import DaemonSettings, HookSpec, UiSettings
from orion.tui.sink import IpcSink, NullSink, SessionSink

if TYPE_CHECKING:
    from orion.core.events import Action
    from orion.governance.permissions import ActionLevel
    from orion.tui.session import AgentSession

logger = logging.getLogger(__name__)

SessionFactory = Callable[..., "AgentSession"]
PRESENCE_TICK_S = 60.0
#: Resposta do Telegram acima disso vira resumo + "ver no terminal" (ADR-057).
TELEGRAM_LONG_REPLY = 3500
#: Intervalo do "digitando..." enquanto um turno do Telegram roda (a ação dura ~5 s no app).
TELEGRAM_TYPING_EVERY_S = 4.0
TELEGRAM_HELP = (
    "ORION pelo Telegram. Texto livre vira pedido na thread 'telegram' da daily.\n"
    "/status missão, cota e pendências · /pausar para missões (e envios) · /retomar · /hoje cartão da daily"
)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def default_session_factory(**kwargs: Any) -> AgentSession:
    from orion.tui.session import AgentSession

    return AgentSession(**kwargs)


class _ClientPort:
    """``AttachedClientPort`` sobre o servidor IPC."""

    def __init__(self, server: IpcServer) -> None:
        self._server = server

    def has_clients(self) -> bool:
        return self._server.subscriber_count > 0

    async def deliver(self, message: OutgoingMessage, delivery: Delivery) -> None:
        self._server.publish(
            {
                "kind": "notify",
                "message": message.model_dump(mode="json"),
                "delivery": delivery.model_dump(mode="json"),
            }
        )


class _EnvelopeNotifier:
    """``NotifierPort`` que publica envelopes no stream do IPC."""

    def __init__(self, publish: Callable[[dict[str, Any]], None]) -> None:
        self._publish = publish

    def notify(self, event: AgentEventEnvelope) -> None:
        self._publish({"kind": "agent_event", "event": event.model_dump(mode="json")})


class ScheduleTriage:
    """Triagem determinística por workspace do agendamento (custo zero)."""

    def __init__(self, store: ScheduleStore) -> None:
        self._store = store
        self._by_workspace: dict[Path, DeterministicTriage] = {}

    async def should_wake(self, ctx: TriageContext) -> TriageDecision:
        schedule = self._store.get(ctx.loop_id)
        if schedule is None:
            return TriageDecision(wake=True, reason="agendamento sem registro", conclusive=False)
        workspace = Path(schedule.workspace)
        triage = self._by_workspace.setdefault(workspace, DeterministicTriage(workspace))
        return await triage.should_wake(ctx)


class OrionDaemon:
    """Processo de usuário opt-in que mantém agenda, Inbox e sessão vivas."""

    def __init__(
        self,
        home: Path,
        *,
        settings: DaemonSettings | None = None,
        ui: UiSettings | None = None,
        socket: Path | None = None,
        session_factory: SessionFactory = default_session_factory,
        probe: HardwareProbe | None = None,
        sampler: Callable[[], PressureSample] | None = None,
        desktop: DesktopNotifier | None = None,
        telegram: TelegramNotifier | None = None,
        clock: Callable[[], datetime] = _utcnow,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        wait_stable: bool = True,
    ) -> None:
        self.home = home
        self.settings = settings or DaemonSettings()
        self.ui = ui or UiSettings()
        self.socket = socket or ipc.socket_path(home)
        self._session_factory = session_factory
        self._probe = probe or HardwareProbe(home=home)
        self._sampler = sampler
        self._clock = clock
        self._monotonic = monotonic
        self._sleep = sleep
        self._wait_stable = wait_stable
        self.daemon_id = f"daemon_{uuid.uuid4().hex[:8]}"

        self.server = IpcServer(self.socket)
        self.registry = ComponentRegistry()
        self.store = ScheduleStore(home / "schedules.db")
        self.inbox = Inbox(home / "inbox.db", clock=clock)
        self.activity = ActivityLog(home / "activity.json")
        self._facts: Any = None
        self.presence = PresencePolicy(self._presence_rules, self.activity)
        self._desktop = desktop
        self._telegram = telegram
        self.router = OutputRouter(
            inbox=self.inbox,
            presence=self.presence,
            clients=_ClientPort(self.server),
            desktop=self._desktop_notifier(),
            telegram=telegram,
            clock=clock,
            telegram_allow_presence=self.settings.notifications.telegram_allow_presence,
        )
        # v0.5.4 Sprint 2: cota (ADR-056), interruptor e missões (ADR-055), Telegram de entrada (ADR-057).
        self._user = self._load_user_settings()
        self.pause = PauseSwitch(home)
        self.quota = self._open_quota()
        self.missions = MissionStore(home / "missions.db")
        self.mission_runner = MissionRunner(
            self.missions,
            self._mission_port,
            report=self._mission_report,
            used_requests=self._mission_requests,
            daily_limit=self._known_daily_limit,
            paused=self.pause.is_paused,
            allow_low_quota=self._user.missions.allow_low_quota,
            min_daily_limit=self._user.missions.min_daily_limit,
            clock=clock,
        )
        self._tg_session: AgentSession | None = None
        self._tg_lock = asyncio.Lock()
        #: Início (monotônico) do turno do Telegram em curso; None sem turno.
        self._tg_turn_started: float | None = None
        self._bg: set[asyncio.Task[Any]] = set()
        self.notifier = _EnvelopeNotifier(self.server.publish)
        self.jobs = JobSupervisor(
            home,
            publish=self._publish_job,
            headroom=self._headroom,
            max_concurrent=self.settings.max_concurrent_jobs,
        )
        self.runner = SchedulerRunner(
            self.store,
            self.fire,
            triage=ScheduleTriage(self.store),
            notifier=self.notifier,
            clock=clock,
            sleep=sleep,
            owner=self.daemon_id,
        )
        self.monitor: PressureMonitor | None = None
        self.profile: BootProfile = "minimal"
        self.stabilize: StabilizeResult | None = None
        #: Toda criação de chamada ao provider, com origem (prova de idle = 0, ADR-022).
        self.provider_calls: list[tuple[datetime, str]] = []
        self.started_at: datetime | None = None
        self._session: AgentSession | None = None
        self._session_lock = asyncio.Lock()
        self._stop = asyncio.Event()
        self._tasks: list[asyncio.Task[Any]] = []
        self._lock: SchedulerLock | None = None
        self._briefings_sent: dict[str, date] = {}
        self._register_methods()

    # ------------------------------------------------------------------
    # Montagem
    # ------------------------------------------------------------------

    def _load_user_settings(self) -> Any:
        from orion.settings.loader import load_settings
        from orion.settings.models import Settings

        try:
            return load_settings(self.home).effective
        except Exception as exc:  # noqa: BLE001 - settings ilegíveis: padrões seguros
            logger.warning("daemon: settings do usuário ilegíveis: %s", exc)
            return Settings()

    def _open_quota(self) -> Any:
        from orion.gateway.quota import open_quota

        try:
            # Relógio real: a sessão conta com a data UTC de verdade (mesmo dia nos dois lados).
            return open_quota(self.home, self._user)
        except Exception as exc:  # noqa: BLE001
            logger.warning("daemon: cota de requisições indisponível: %s", exc)
            return None

    def _spawn(self, coro: Awaitable[Any]) -> asyncio.Task[Any]:
        task: asyncio.Task[Any] = asyncio.ensure_future(coro)
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)
        return task

    def _desktop_notifier(self) -> DesktopNotifier | None:
        if self._desktop is not None:
            return self._desktop
        if not self.settings.notifications.desktop:
            return None
        notifier = DesktopNotifier()
        return notifier if notifier.available() else None

    def _open_facts(self) -> Any:
        if self._facts is None:
            try:
                from orion.memory.facts_store import FactsStore

                store = FactsStore(self.home / "facts.db")
                store.initialize()
                self._facts = store
            except Exception as exc:
                logger.warning("daemon: memória indisponível para a presença: %s", exc)
                return None
        return self._facts

    def _presence_rules(self) -> list[PresenceRule]:
        facts = self._open_facts()
        return PresenceRuleStore(facts).list_active() if facts is not None else []

    def _register_components(self) -> None:
        for name in ("ipc", "scheduler", "audit"):
            self.registry.register(FunctionComponent(name, essential=True, cost="low"))
        self.registry.register(FunctionComponent("notifier", cost="low"))
        self.registry.register_lazy("session", self._load_session_component, cost="high")
        self.registry.register_lazy("telegram", self._load_telegram_component, cost="medium")

    async def _load_session_component(self) -> Sleepable:
        return FunctionComponent("session", cost="high", on_sleep=self._drop_session)

    async def _load_telegram_component(self) -> Sleepable:
        notify = self.settings.notifications
        if self._telegram is None and notify.telegram and notify.telegram_chat_id is not None:
            token = load_telegram_token(self.home)
            if token:
                self._telegram = TelegramNotifier(token, notify.telegram_chat_id)
                self.router._telegram = self._telegram  # noqa: SLF001 - carga preguiçosa

        async def drop() -> None:
            if self._telegram is not None:
                with contextlib.suppress(Exception):
                    await self._telegram.aclose()
            self._telegram = None
            self.router._telegram = None  # noqa: SLF001

        return FunctionComponent("telegram", cost="medium", on_sleep=drop)

    async def _drop_session(self) -> None:
        async with self._session_lock:
            if self._session is not None:
                await asyncio.to_thread(self._session.shutdown)
                self._session = None
            if self._tg_session is not None:
                await asyncio.to_thread(self._tg_session.shutdown)
                self._tg_session = None

    def _register_methods(self) -> None:
        s = self.server
        s.register("ping", self._rpc_ping)
        s.register("status", self._rpc_status)
        s.register("activity", self._rpc_activity)
        s.register("inbox.list", self._rpc_inbox_list)
        s.register("inbox.resolve", self._rpc_inbox_resolve)
        s.register("schedule.list", self._rpc_schedule_list)
        s.register("schedule.runs", self._rpc_schedule_runs)
        s.register("schedule.reload", self._rpc_schedule_reload)
        s.register("prompt", self._rpc_prompt)
        s.register("shutdown", self._rpc_shutdown)
        s.register("mission.list", self._rpc_mission_list)
        s.register("quota.status", self._rpc_quota_status)
        s.register("pause", self._rpc_pause)

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Arranque escalonado. Levanta ``SchedulerLocked`` se outro daemon já roda."""
        self._lock = SchedulerLock(self.home / "daemon.lock")
        self._lock.acquire()
        self.started_at = self._clock()
        snapshot = await asyncio.to_thread(self._probe.snapshot)
        self.profile = choose_profile(snapshot, self.settings.boot_profile)
        self.registry.allowed = PROFILE_COMPONENTS[self.profile]
        self._register_components()
        await self.server.start()  # o IPC sobe antes: status responde durante a espera
        if self._wait_stable:
            self.stabilize = await wait_until_stable(
                self._probe,
                thresholds=self.settings.pressure,
                max_wait_s=self.settings.stabilize_max_wait_s,
                clock=self._monotonic,
                sleep=self._sleep,
            )
        sampler = self._sampler or default_sampler()
        self.monitor = PressureMonitor(self.registry, self.settings.pressure, sampler, clock=self._monotonic)
        self._tasks = [
            asyncio.create_task(self.runner.run_forever(), name="orion-scheduler"),
            asyncio.create_task(self.monitor.run(sleep=self._sleep), name="orion-pressure"),
            asyncio.create_task(self._presence_loop(), name="orion-presence"),
        ]
        if self._key_refresh_enabled():
            await self.refresh_quota()
            self._tasks.append(asyncio.create_task(self._quota_loop(), name="orion-quota"))
        if self._telegram_inbound_enabled():
            self._tasks.append(asyncio.create_task(self._telegram_loop(), name="orion-telegram"))
        await self.mission_runner.resume_interrupted()
        logger.info("daemon %s ativo (perfil %s)", self.daemon_id, self.profile)

    async def serve_forever(self) -> None:
        await self.start()
        try:
            await self._stop.wait()
        finally:
            await self.close()

    def request_stop(self) -> None:
        self._stop.set()

    async def close(self) -> None:
        self.runner.stop()
        await self.mission_runner.stop_all()
        for task in list(self._bg):
            task.cancel()
        for task in list(self._bg):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        if self.monitor is not None:
            self.monitor.stop()
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._tasks = []
        await self._drop_session()
        await self.server.stop()
        if self._telegram is not None:
            with contextlib.suppress(Exception):
                await self._telegram.aclose()
        self.store.close()
        self.inbox.close()
        self.missions.close()
        if self.quota is not None:
            with contextlib.suppress(Exception):
                self.quota.close()
        if self._facts is not None:
            with contextlib.suppress(Exception):
                self._facts.close()
        if self._lock is not None:
            self._lock.release()
            self._lock = None

    # ------------------------------------------------------------------
    # Pressão, presença, jobs
    # ------------------------------------------------------------------

    def _headroom(self) -> str | None:
        if self.monitor is not None and self.monitor.state == "pressured":
            return "sistema sob pressão: job adiado"
        return None

    def _publish_job(self, payload: dict[str, Any]) -> None:
        self.server.publish(payload)

    async def _presence_loop(self) -> None:
        while not self._stop.is_set():
            await self._sleep(PRESENCE_TICK_S)
            await self.presence_tick()

    async def presence_tick(self) -> None:
        """Expira aprovações vencidas e entrega o resumo quando a regra permite (sem LLM)."""
        now = self._clock()
        self.inbox.expire_due(now)
        due = self.presence.due_briefings(now, self._briefings_sent)
        for rule in due:
            self._briefings_sent[rule.key] = now.date()
        if due or not self.presence.quiet_now(now):
            await self.router.flush_digest()

    # ------------------------------------------------------------------
    # Disparo de agendamentos
    # ------------------------------------------------------------------

    def _counting(self, factory: Callable[[Any], Any], origin: str) -> Callable[[Any], Any]:
        def wrapped(spec: Any) -> Any:
            self.provider_calls.append((self._clock(), origin))
            return factory(spec)

        return wrapped

    def _new_session(
        self,
        workspace: Path,
        *,
        origin: str,
        sink: SessionSink,
        ask_pep: Callable[[Action, ActionLevel], Awaitable[Any]] | None,
        **extra: Any,
    ) -> AgentSession:
        session = self._session_factory(
            workspace=workspace, home=self.home, sink=sink, origin=origin, ask_pep=ask_pep, **extra
        )
        session._provider_factory = self._counting(session._provider_factory, origin)  # noqa: SLF001
        return session

    async def fire(self, schedule: Schedule) -> FireOutcome:
        """Um disparo: sessão limpa, não interativa e com autonomia limitada (origin=cron)."""
        from orion.core.events import Action
        from orion.governance.pep import ActionDenied, min_mode

        if schedule.mission_id:
            return self._fire_mission(schedule)
        workspace = Path(schedule.workspace)
        if not workspace.is_dir():
            return FireOutcome(status="failed", detail=f"workspace inexistente: {workspace}")
        sink = NullSink()
        session = await asyncio.to_thread(
            self._new_session, workspace, origin="cron", sink=sink, ask_pep=None
        )
        try:
            if session.settings.project_needs_trust:
                return FireOutcome(status="denied", detail="projeto não confiável: agendamento não roda")
            session.pep.set_interactive(False)
            session.pep.set_mode(min_mode(session.pep.mode, schedule.autonomy))
            # Sem humano: Presença e Nuclear viram pendência na Inbox, nunca execução (ADR-046).
            session.pep.set_deferral(self._inbox_deferral(f"cron:{schedule.id}"))
            # ADR-055: o teto de USD do agendamento vale por disparo (além do teto diário da origem).
            spent = session.ledger.spent_by_origin().get("cron", 0.0)
            cap = session.budget.origin_budget_usd.get("cron")
            run_cap = spent + schedule.budget_usd
            session.budget.origin_budget_usd["cron"] = run_cap if cap is None else min(cap, run_cap)
            await session.fire_hook("ScheduleFire", {"schedule_id": schedule.id, "spec": schedule.spec})
            if schedule.action == "command":
                outcome = await self._fire_command(session, schedule, Action, ActionDenied)
            elif schedule.agent and schedule.agent != "general-purpose":
                result = await session.run_subagent(schedule.agent, schedule.prompt, origin="cron")
                cost = session.cost_total + session.agent_usage.cost_usd
                status = "ok" if result.ok else "failed"
                outcome = FireOutcome(status=status, detail=result.summary or (result.error or ""), cost_usd=cost)  # type: ignore[arg-type]
            else:
                answer = await session.run_turn(schedule.prompt)
                cost = session.cost_total + session.agent_usage.cost_usd
                if answer is None:
                    detail = "; ".join(sink.notices) or "turno sem resposta"
                    outcome = FireOutcome(status="failed", detail=detail, cost_usd=cost)
                else:
                    outcome = FireOutcome(status="ok", detail=answer, cost_usd=cost)
        finally:
            await asyncio.to_thread(session.shutdown)
        await self.router.send(
            OutgoingMessage(
                kind="job" if schedule.action == "command" else "message",
                title=f"Agendamento {schedule.id}: {outcome.status}",
                body=outcome.detail[:1500],
                priority="high" if outcome.status in ("failed", "denied") else "normal",
                origin="cron",
                payload={"schedule_id": schedule.id},
            )
        )
        return outcome

    def _inbox_deferral(self, origin: str) -> Callable[[Any], Awaitable[str]]:
        """Entrega ao Senhor uma ação de Presença/Nuclear que o job não pôde rodar."""

        async def defer(pending: Any) -> str:
            message = OutgoingMessage(
                kind="alert",
                title=f"Pendência ({pending.band.label}): {pending.tool}",
                body=f"{pending.summary}\nMotivo: {pending.reason}\nO job seguiu sem este passo.",
                priority="high",
                origin="cron",
                payload={
                    "pending_action": True,
                    "action_id": pending.action_id,
                    "band": pending.band.label,
                    "source": origin,
                },
            )
            await self.router.send(message)
            return message.id

        return defer

    async def _fire_command(
        self, session: AgentSession, schedule: Schedule, action_cls: Any, denied_cls: Any
    ) -> FireOutcome:
        command = schedule.command or ""
        action = action_cls(tool="run_command", params={"command": command})
        try:
            approved = await session.pep.evaluate(action)
        except denied_cls as exc:
            pending = getattr(exc, "pending_id", "")
            if pending:
                return FireOutcome(status="skipped", detail=f"pendência na Inbox ({pending}): {exc.reason}")
            return FireOutcome(status="denied", detail=str(exc))
        if not approved:
            return FireOutcome(status="denied", detail="o PEP negou o comando")
        result = await self.jobs.run(
            f"{schedule.id}_{uuid.uuid4().hex[:6]}", command, cwd=Path(schedule.workspace)
        )
        status = {"ok": "ok", "refused": "skipped"}.get(result.status, "failed")
        detail = result.reason or result.tail[-1000:]
        return FireOutcome(status=status, detail=detail)  # type: ignore[arg-type]

    # ------------------------------------------------------------------
    # Sessão do daemon (attach)
    # ------------------------------------------------------------------

    def _approval_for(self, holder: dict[str, Any]) -> Callable[[Action, ActionLevel], Awaitable[bool]]:
        """Aprovação remota que conhece a faixa (Telegram só aprova Presença com opt-in)."""

        async def ask(action: Action, level: ActionLevel) -> bool:
            band = ""
            session = holder.get("session")
            if session is not None:
                with contextlib.suppress(Exception):
                    band = session.pep.band_of(action).band.label
            return await self._remote_approval(action, level, band=band)

        return ask

    async def _remote_approval(self, action: Action, level: ActionLevel, *, band: str = "") -> bool:
        params = ", ".join(f"{k}={str(v)[:80]}" for k, v in action.params.items())
        message = OutgoingMessage(
            kind="approval",
            title=f"{action.tool} aguardando autorização",
            body=params[:600],
            priority="high",
            origin="daemon",
            actions=[NotifyAction(id="approve", label="Aprovar"), NotifyAction(id="deny", label="Negar")],
            ttl_s=self.settings.notifications.approval_ttl_s,
            payload={
                "action_id": action.event_id,
                "level": int(level),
                "band": band,
                **({"nuclear": True} if band == "nuclear" else {}),
            },
        )
        outcome = await self.router.request_approval(message, ttl_s=message.ttl_s or 600)
        return outcome.approved

    async def session(self) -> AgentSession:
        """Sessão viva do daemon (carregada sob demanda; dorme sob pressão)."""
        await self.registry.acquire("session")
        async with self._session_lock:
            if self._session is None:
                sink = IpcSink(self.server.publish, show_thinking=self.ui.show_thinking)
                holder: dict[str, Any] = {}
                self._session = await asyncio.to_thread(
                    self._new_session,
                    Path.home(),
                    origin="daemon",
                    sink=sink,
                    ask_pep=self._approval_for(holder),
                )
                holder["session"] = self._session
                self._session.pep.set_trust_offer(self._remote_trust_offer)
            return self._session

    # ------------------------------------------------------------------
    # Métodos RPC
    # ------------------------------------------------------------------

    async def _rpc_ping(self, params: dict[str, Any], conn: Connection) -> Any:
        return {"pong": True, "version": __version__, "protocol": ipc.PROTOCOL_VERSION}

    def idle_provider_calls(self, since: datetime) -> int:
        return sum(1 for at, _origin in self.provider_calls if at >= since)

    async def _rpc_status(self, params: dict[str, Any], conn: Connection) -> Any:
        next_due = self.store.next_due_at()
        return {
            "daemon_id": self.daemon_id,
            "pid": os.getpid(),
            "version": __version__,
            "profile": self.profile,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "components": self.registry.states(),
            "pressure": self.monitor.state if self.monitor else "normal",
            "schedules": len(self.store.list(enabled_only=True)),
            "next_due": next_due.isoformat() if next_due else None,
            "inbox_pending": self.inbox.pending_count(),
            "clients": self.server.subscriber_count,
            "provider_calls": len(self.provider_calls),
            "quiet": self.presence.quiet_now(self._clock()),
            "stabilized": None if self.stabilize is None else self.stabilize.stable,
            "paused": self.pause.is_paused(),
            "missions_active": self.mission_runner.active(),
            "quota": asdict(self.quota.snapshot()) if self.quota is not None else None,
        }

    async def _rpc_activity(self, params: dict[str, Any], conn: Connection) -> Any:
        self.activity.record(self._clock())
        return {"ok": True}

    async def _rpc_inbox_list(self, params: dict[str, Any], conn: Connection) -> Any:
        status = params.get("status")
        items = self.inbox.list(status=status if status in ("pending", "resolved", "expired", "read") else None)
        return [item.model_dump(mode="json") for item in items]

    async def _rpc_inbox_resolve(self, params: dict[str, Any], conn: Connection) -> Any:
        item_id = str(params.get("id", ""))
        action = str(params.get("action", ""))
        if not item_id or not action:
            raise ipc.IpcError(ipc.INVALID_PARAMS, "informe id e action")
        self.activity.record(self._clock())
        resolved = self.inbox.resolve(item_id, action, "client")
        if resolved:
            self._after_resolution(item_id, action)
        return {"resolved": resolved}

    async def _rpc_schedule_list(self, params: dict[str, Any], conn: Connection) -> Any:
        return [s.model_dump(mode="json") for s in self.store.list()]

    async def _rpc_schedule_runs(self, params: dict[str, Any], conn: Connection) -> Any:
        runs = self.store.runs(str(params.get("id", "")), limit=int(params.get("limit", 20)))
        return [r.model_dump(mode="json") for r in runs]

    async def _rpc_schedule_reload(self, params: dict[str, Any], conn: Connection) -> Any:
        self.runner.wake()
        return {"ok": True}

    async def _rpc_prompt(self, params: dict[str, Any], conn: Connection) -> Any:
        text = str(params.get("text", "")).strip()
        if not text:
            raise ipc.IpcError(ipc.INVALID_PARAMS, "texto vazio")
        self.activity.record(self._clock())
        try:
            session = await self.session()
        except ComponentNotAllowed as exc:
            raise ipc.IpcError(
                ipc.DENIED, f"perfil {self.profile} não carrega a sessão ({exc}); use a TUI local"
            ) from exc
        session.origin = "user"  # o Senhor digitando pelo attach
        answer = await session.run_turn(text)
        return {"answer": answer}

    async def _rpc_shutdown(self, params: dict[str, Any], conn: Connection) -> Any:
        asyncio.get_running_loop().call_later(0.05, self.request_stop)
        return {"stopping": True}

    # ------------------------------------------------------------------
    # Cota de requisições (ADR-056)
    # ------------------------------------------------------------------

    @staticmethod
    def _key_refresh_enabled() -> bool:
        return os.environ.get("ORION_KEY_REFRESH", "1") != "0"

    async def refresh_quota(self, *, force: bool = False) -> Any:
        """Relê o ``/api/v1/key`` (sem custo, sem registrar a chave)."""
        if self.quota is None:
            return None
        from orion.gateway.credentials import load_openrouter_key
        from orion.gateway.quota import refresh_limits

        key = await asyncio.to_thread(load_openrouter_key, self.home)
        return await refresh_limits(self.quota, key, force=force)

    async def _quota_loop(self) -> None:
        from orion.gateway.quota import KEY_REFRESH_S

        while not self._stop.is_set():
            await self._sleep(KEY_REFRESH_S)
            with contextlib.suppress(Exception):
                await self.refresh_quota()

    def _known_daily_limit(self) -> int | None:
        limits = self.quota.limits() if self.quota is not None else None
        return limits.daily_limit if limits is not None else None

    def _mission_requests(self) -> int:
        return self.quota.used_by_origin("mission") if self.quota is not None else 0

    # ------------------------------------------------------------------
    # Missões (ADR-055)
    # ------------------------------------------------------------------

    def _fire_mission(self, schedule: Schedule) -> FireOutcome:
        mission = self.missions.mission(schedule.mission_id or "")
        if mission is None:
            return FireOutcome(status="failed", detail=f"missão {schedule.mission_id} não existe")
        ok, why = self.mission_runner.launch(mission)
        return FireOutcome(status="ok" if ok else "skipped", detail=f"{mission.title}: {why}")

    async def _mission_port(self, mission: Mission, run: MissionRun) -> SessionStepPort:
        def make(workspace: Path) -> AgentSession:
            return self._new_session(workspace, origin="mission", sink=NullSink(), ask_pep=None)

        return await SessionStepPort.open(make, mission, run, self._mission_pending)

    async def _mission_pending(self, pending: Any, mission: Mission, run: MissionRun, step: StepState) -> str:
        """Sem humano na missão: a ação vira item da Inbox com botões (Nuclear: só no terminal)."""
        band = pending.band.label
        nuclear = band == "nuclear"
        actions = [] if nuclear else [NotifyAction(id="approve", label="Aprovar"), NotifyAction(id="deny", label="Negar")]
        tail = (
            "Nuclear: só no terminal, com presença verificada."
            if nuclear
            else "A missão seguiu sem este passo; aprovado, ele volta à fila."
        )
        message = OutgoingMessage(
            kind="approval",
            title=f"Missão {mission.title}: pendência ({band})",
            body=f"{pending.summary}\nMotivo: {pending.reason}\nPasso {step.index + 1}: {step.prompt[:200]}\n{tail}",
            priority="high",
            origin="mission",
            actions=actions,
            payload={
                "pending_action": True,
                "action_id": pending.action_id,
                "band": band,
                "source": f"mission:{mission.id}",
                "mission_id": mission.id,
                "run_id": run.id,
                "step": step.index,
                "tool": pending.tool,
                "command": str(pending.params.get("command", "") or ""),
                "path": str(pending.params.get("path", "") or ""),
            },
        )
        await self.router.send(message)
        return message.id

    async def _mission_report(self, mission: Mission, run: MissionRun) -> None:
        await self.router.send(
            OutgoingMessage(
                kind="message",
                title=f"Missão {mission.title}: relatório de {run.day}",
                body=run.report[:3500],
                priority="high",
                origin="mission",
                payload={"mission_id": mission.id, "run_id": run.id, "report": True},
            )
        )

    def _after_resolution(self, item_id: str, action_id: str) -> None:
        """O Senhor respondeu um item: pendência de missão volta à fila; a decisão soma no placar."""
        item = self.inbox.get(item_id)
        if item is None or not item.payload.get("pending_action") or not item.payload.get("mission_id"):
            return
        band = str(item.payload.get("band", ""))
        approved = action_id == "approve" and band != "nuclear"
        tool = str(item.payload.get("tool", ""))
        command = str(item.payload.get("command", ""))
        if tool == "run_command" and command and band != "nuclear":
            self._score_trust(command, approved)
        act = ApprovedAction(tool=tool, command=command, path=str(item.payload.get("path", ""))) if approved else None
        self.mission_runner.resolve_pending(item_id, approved, act)

    def _score_trust(self, command: str, approved: bool) -> None:
        """Aprovação/recusa vinda da Inbox ou do Telegram soma no placar da classe (ADR-061)."""
        from orion.governance.trust_ledger import ClassTrust, class_signature

        sig = class_signature(command)
        if sig is None:
            return
        try:
            trust = ClassTrust(self.home / "command_trust.db")
            tc = trust.record(sig, approved=approved, example=command)
            if approved and tc.offer_due:
                offered = trust.mark_offered(sig)
                if offered is not None:
                    self._remote_trust_offer(offered)
        except Exception:  # noqa: BLE001 - placar indisponível nunca derruba a resolução
            logger.warning("daemon: placar de confiança indisponível", exc_info=True)

    def _remote_trust_offer(self, offer: Any) -> None:
        """Oferta "sempre permitir?" sem bloquear o turno: aceite chega depois (ADR-061)."""
        signature = str(offer.signature)

        async def ask() -> None:
            from orion.governance.trust_ledger import ClassTrust

            message = OutgoingMessage(
                kind="approval",
                title=f"Sempre permitir `{signature}`?",
                body=f"{offer.approvals} aprovações em {len(offer.days)} dias, nenhuma recusa. Revogável em /trust.",
                origin="daemon",
                actions=[NotifyAction(id="approve", label="Sempre permitir"), NotifyAction(id="deny", label="Agora não")],
                payload={"trust_offer": signature},
            )
            outcome = await self.router.request_approval(message, ttl_s=86_400)
            trust = ClassTrust(self.home / "command_trust.db")
            if outcome.action_id == "approve":
                trust.accept(signature)
            elif outcome.action_id == "deny":
                trust.decline(signature)

        self._spawn(ask())

    # ------------------------------------------------------------------
    # Telegram de entrada (ADR-057)
    # ------------------------------------------------------------------

    def _telegram_inbound_enabled(self) -> bool:
        notify = self.settings.notifications
        if not (notify.telegram and notify.telegram_inbound and notify.telegram_chat_id is not None):
            return False
        return self._telegram is not None or load_telegram_token(self.home) is not None

    async def _telegram_loop(self) -> None:
        """Um único ``getUpdates`` (mensagens e botões) enquanto o daemon vive. Zero LLM."""
        while not self._stop.is_set():
            try:
                await self.registry.acquire("telegram")
            except ComponentNotAllowed:
                return
            tg = self._telegram
            if tg is None:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), timeout=60)
                continue
            self.bind_telegram(tg)
            await tg.run_updates(self._stop)

    def bind_telegram(self, tg: TelegramNotifier) -> None:
        """Liga os tratadores de entrada (texto, botões, remetente recusado) ao bot."""
        tg.on_message = self._on_telegram_text
        tg.on_callback = self._on_telegram_callback
        tg.on_rejected = self._audit_telegram_rejection

    def _audit_telegram_rejection(self, reason: str, sender: int | None) -> None:
        from orion.governance.audit import AuditLogger

        AuditLogger(self.home / "audit.log").log_event(
            kind="telegram_rejected", detail={"origin": "telegram", "rejected": reason, "sender": sender}
        )

    async def _on_telegram_callback(self, msg_id: str, action_id: str) -> bool:
        item = self.inbox.get(msg_id)
        if item is None or action_id not in {a.id for a in item.actions}:
            return False
        band = str(item.payload.get("band", ""))
        if item.payload.get("nuclear") or band == "nuclear":
            return False
        if band == "presença" and not self.settings.notifications.telegram_allow_presence:
            return False
        if not self.inbox.resolve(msg_id, action_id, "telegram"):
            return False
        self.activity.record(self._clock())
        self._after_resolution(msg_id, action_id)
        return True

    async def _on_telegram_text(self, incoming: IncomingText) -> None:
        self.activity.record(self._clock())
        text = incoming.text
        if text.startswith("/"):
            await self._telegram_reply(await self.telegram_command(text))
            return
        # Nunca bloqueia o laço: aprovações deste pedido chegam pelo mesmo getUpdates.
        self._spawn(self._telegram_prompt(text))

    async def telegram_command(self, text: str) -> str:
        command = text.split()[0].lower().split("@", 1)[0]
        if command == "/status":
            return self.status_text()
        if command == "/pausar":
            self.pause.pause("telegram")
            stopped = await self.mission_runner.pause_all()
            return "Pausado. " + (f"Missões paradas: {', '.join(stopped)}." if stopped else "Nenhuma missão em curso.") + " /retomar libera."
        if command == "/retomar":
            was = self.pause.resume()
            resumed = self.mission_runner.resume_paused()
            head = "Retomado." if was else "Não estava pausado."
            return head + (f" Missões de volta: {', '.join(resumed)}." if resumed else "")
        if command == "/hoje":
            return await asyncio.to_thread(self._daily_card_text)
        if command in ("/start", "/ajuda", "/help"):
            return TELEGRAM_HELP
        return f"Comando desconhecido: {command}.\n{TELEGRAM_HELP}"

    def status_text(self) -> str:
        lines = [f"ORION {__version__} · daemon {self.profile}"]
        if self.pause.is_paused():
            lines.append("PAUSADO (/retomar libera)")
        active = set(self.mission_runner.active())
        for mission in self.missions.missions():
            runs = self.missions.runs(mission.id, limit=1)
            last = runs[0] if runs else None
            if mission.id in active and last is not None:
                counts = last.counts()
                state = f"em andamento · {counts.get('done', 0)}/{len(last.steps)} passos · {last.requests_used} req"
            elif last is not None:
                state = f"última {last.day}: {last.status}"
            else:
                state = "nunca rodou"
            lines.append(f"Missão {mission.title} [{mission.window_start}–{mission.window_end}]: {state}")
        if self.quota is not None:
            lines += [f"Cota: {line}" for line in self.quota.snapshot().lines()]
        lines.append(f"Inbox: {self.inbox.pending_count()} pendente(s)")
        return "\n".join(lines)

    def _daily_card_text(self) -> str:
        from orion.sessions.daily import DailyBook
        from orion.sessions.index import SessionIndex
        from orion.sessions.store import JsonlSessionStore

        try:
            index = SessionIndex(self.home / "sessions.db")
        except Exception as exc:  # noqa: BLE001
            return f"Daily indisponível: {exc}"
        try:
            store = JsonlSessionStore(self.home / "sessions", self.home, index=index)
            book = DailyBook(index, store)
            card = book.card(book.ensure().today)
            return str(card.get("summary") or "Daily sem pedidos ainda.")
        except Exception as exc:  # noqa: BLE001
            return f"Daily indisponível: {exc}"
        finally:
            with contextlib.suppress(Exception):
                index.close()

    async def telegram_session(self) -> AgentSession:
        """Sessão do Telegram: ``origin=telegram``, thread "telegram" da daily (ADR-057)."""
        await self.registry.acquire("session")
        async with self._session_lock:
            if self._tg_session is None:
                sink = IpcSink(self.server.publish, show_thinking=False)
                holder: dict[str, Any] = {}
                session = await asyncio.to_thread(
                    self._new_session,
                    Path.home(),
                    origin="telegram",
                    sink=sink,
                    ask_pep=self._approval_for(holder),
                    daily=False,
                )
                holder["session"] = session
                session.pep.set_trust_offer(self._remote_trust_offer)
                await asyncio.to_thread(session.attach_named_thread, "telegram")
                self._tg_session = session
            return self._tg_session

    async def _telegram_prompt(self, text: str) -> None:
        """Um pedido do Telegram por vez, mas o Senhor nunca fica sem retorno (Sprint 2.1)."""
        if self._tg_lock.locked() and self._tg_turn_started is not None:
            busy_for = int(time.monotonic() - self._tg_turn_started)
            await self._telegram_reply(f"Ainda estou no pedido anterior (há {busy_for} s); este vem em seguida.")
        async with self._tg_lock:
            try:
                session = await self.telegram_session()
            except ComponentNotAllowed:
                await self._telegram_reply(f"Perfil {self.profile}: a sessão não carrega nesta máquina agora.")
                return
            started = time.time()
            self._tg_turn_started = time.monotonic()
            logger.info("telegram: turno começou (%d caracteres)", len(text))
            typing = asyncio.ensure_future(self._telegram_typing())
            answer: str | None
            try:
                answer = await session.run_turn(text)
                fallback = session.last_quota_error or "veja o terminal (orion-agent attach)."
            except Exception as exc:  # noqa: BLE001 - o Senhor sempre recebe retorno
                logger.exception("telegram: turno falhou")
                answer, fallback = None, f"falha inesperada ({type(exc).__name__}); detalhes no log do daemon."
            finally:
                typing.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await typing
                logger.info("telegram: turno terminou em %.1f s", time.monotonic() - self._tg_turn_started)
                self._tg_turn_started = None
            await self._telegram_reply(answer if answer is not None else "Não consegui concluir: " + fallback)
            await self._telegram_screens(started)

    async def _telegram_typing(self) -> None:
        """"digitando..." no app enquanto o turno roda: zero tokens, só a Bot API."""
        while True:
            tg = self._telegram
            if tg is not None:
                await tg.send_chat_action("typing")
            await asyncio.sleep(TELEGRAM_TYPING_EVERY_S)

    async def _telegram_reply(self, text: str) -> None:
        from orion.runtime.tools.desktop import redact_secrets

        tg = self._telegram
        if tg is None:
            return
        clean, _hidden = redact_secrets(text)
        if len(clean) > TELEGRAM_LONG_REPLY:
            self.inbox.add(
                OutgoingMessage(kind="message", title="Resposta completa (Telegram)", body=clean, origin="telegram"),
                status="read",
            )
            clean = clean[:1500].rstrip() + "\n\n(resposta longa: completa no terminal, orion-agent attach, e na Inbox)"
        await tg.send_text(clean)

    async def _telegram_screens(self, since: float) -> None:
        """Screenshots tirados durante o pedido saem por ``sendPhoto`` (até 3)."""
        tg = self._telegram
        folder = self.home / "cache" / "screens"
        if tg is None or not folder.is_dir():
            return
        fresh = sorted(
            (p for p in folder.glob("*.png") if p.stat().st_mtime >= since), key=lambda p: p.stat().st_mtime
        )
        for png in fresh[-3:]:
            await tg.send_photo(png, caption="screenshot")

    # ------------------------------------------------------------------
    # RPC da Sprint 2
    # ------------------------------------------------------------------

    async def _rpc_mission_list(self, params: dict[str, Any], conn: Connection) -> Any:
        out = []
        for mission in self.missions.missions():
            runs = self.missions.runs(mission.id, limit=1)
            out.append(
                {
                    "mission": mission.model_dump(mode="json"),
                    "last_run": runs[0].model_dump(mode="json") if runs else None,
                    "active": mission.id in self.mission_runner.active(),
                }
            )
        return out

    async def _rpc_quota_status(self, params: dict[str, Any], conn: Connection) -> Any:
        if self.quota is None:
            return None
        if params.get("refresh"):
            await self.refresh_quota(force=True)
        return asdict(self.quota.snapshot())

    async def _rpc_pause(self, params: dict[str, Any], conn: Connection) -> Any:
        if params.get("on", True):
            self.pause.pause("client")
            return {"paused": True, "stopped": await self.mission_runner.pause_all()}
        self.pause.resume()
        return {"paused": False, "resumed": self.mission_runner.resume_paused()}



async def run_daemon(
    home: Path,
    settings: DaemonSettings,
    ui: UiSettings,
    *,
    hooks: dict[str, list[HookSpec]] | None = None,
) -> None:
    """Ponto de entrada de ``orion-agent daemon run`` (o que a unit do systemd executa).

    Os hooks ``DaemonStart``/``DaemonStop`` vêm só da camada do usuário (o daemon não tem projeto).
    """
    import signal

    from orion.hooks import HookRunner

    daemon = OrionDaemon(home, settings=settings, ui=ui)
    runner = HookRunner(lambda: hooks or {}, cwd=home)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, daemon.request_stop)
    await daemon.start()
    with contextlib.suppress(Exception):
        await runner.run("DaemonStart", {"daemon_id": daemon.daemon_id, "profile": daemon.profile})
    try:
        await daemon._stop.wait()  # noqa: SLF001
    finally:
        with contextlib.suppress(Exception):
            await runner.run("DaemonStop", {"daemon_id": daemon.daemon_id})
        await daemon.close()
