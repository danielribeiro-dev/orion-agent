"""Daemon da v0.5.4 Sprint 2: missão sem humano, Telegram de entrada, cota e confiança (CA-08, CA-10)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from orion.daemon.app import OrionDaemon
from orion.daemon.missions import Mission
from orion.gateway.quota import KeyLimits
from orion.notify.models import NotifyAction, OutgoingMessage
from orion.notify.telegram import TelegramNotifier
from orion.scheduler.store import Schedule
from orion.settings.models import NotifySettings
from orion.tui.session import AgentMode
from tests.llm_script import use
from tests.unit import test_daemon as _base
from tests.unit.test_daemon import make_daemon

# Fixtures do daemon (reexportadas para o pytest achá-las aqui).
daemon_env = _base.daemon_env
sockdir = _base.sockdir

TOKEN = "123456:SEGREDO-do-bot"
OWNER = 42


def _create(path: Path) -> str:
    return f"python3 -c \"open('{path}', 'w').close()\""


def _limits(daemon: OrionDaemon, daily: int = 1000) -> None:
    assert daemon.quota is not None
    daemon.quota.store_limits(KeyLimits(is_free_tier=daily < 1000, daily_limit=daily, read_at=datetime.now(UTC).isoformat()))


def _mission(env: dict[str, Any], steps: list[str], **kw: Any) -> Mission:
    return Mission(goal="rotina de teste", steps=steps, workspace=str(env["workspace"]), window_start="00:00", window_end="23:59", **kw)


class TestMissionInDaemon:
    async def test_sixty_steps_in_auto_without_questions_and_pending_returns(self, daemon_env: dict[str, Any]) -> None:
        """CA-10: 60 passos em auto sem pergunta; o irreversível vira pendência; aprovado, volta e roda."""
        target = daemon_env["workspace"] / "criado.txt"
        replies: list[Any] = []
        for i in range(60):
            if i == 5:
                replies += [use("run_command", {"command": _create(target)}), "segui sem o passo"]
            else:
                replies.append(f"passo {i} ok")
        replies += [use("run_command", {"command": _create(target)}), "agora rodou"]
        daemon, provider, _clock = make_daemon(daemon_env, replies=replies, mode=AgentMode.AUTO)
        _limits(daemon)
        # Modelo pago no provider roteirizado: sem teto de USD (missão real usa free, US$ 0).
        m = daemon.missions.save_mission(_mission(daemon_env, [f"passo {i}" for i in range(60)], budget_usd=0))
        sch = daemon.store.add(Schedule(spec="every 1h", prompt=m.goal, workspace=str(daemon_env["workspace"]), mission_id=m.id, triage=False))
        outcome = await daemon.fire(sch)
        assert outcome.status == "ok", outcome.detail
        run = await daemon.mission_runner.wait(m.id)
        assert run is not None and run.status == "done"
        counts = run.counts()
        assert counts == {"done": 59, "pending": 1}, [(s.index, s.status, s.detail[:200]) for s in run.steps if s.status != "done"][:4]
        assert not target.exists()
        assert {origin for _at, origin in daemon.provider_calls} == {"mission"}
        pending = [i for i in daemon.inbox.list() if i.payload.get("mission_id") == m.id and i.payload.get("pending_action")]
        assert len(pending) == 1 and [a.id for a in pending[0].actions] == ["approve", "deny"]
        reports = [i for i in daemon.inbox.list() if i.payload.get("report")]
        assert reports and "59 feitos" in reports[0].body
        assert daemon.quota is not None and daemon.quota.used_by_origin("mission") == len(provider.requests)

        resolved = await daemon._rpc_inbox_resolve({"id": pending[0].id, "action": "approve"}, None)  # type: ignore[arg-type]  # noqa: SLF001
        assert resolved == {"resolved": True}
        again = await daemon.mission_runner.wait(m.id)
        assert again is not None and again.step(5).status == "done"  # type: ignore[union-attr]
        assert target.exists()
        from orion.governance.trust_ledger import ClassTrust

        assert ClassTrust(daemon_env["home"] / "command_trust.db").get(f"python3 -c open('{target}', 'w').close()") is not None
        await daemon.close()

    async def test_mission_does_not_start_with_low_quota(self, daemon_env: dict[str, Any]) -> None:
        daemon, provider, _c = make_daemon(daemon_env, replies=["x"], mode=AgentMode.AUTO)
        _limits(daemon, 50)
        m = daemon.missions.save_mission(_mission(daemon_env, ["a"]))
        sch = Schedule(spec="every 1h", prompt="g", workspace=str(daemon_env["workspace"]), mission_id=m.id)
        outcome = await daemon.fire(sch)
        assert outcome.status == "skipped" and "50" in outcome.detail
        assert provider.requests == []
        missing = await daemon.fire(Schedule(spec="every 1h", prompt="g", workspace="/", mission_id="mis_nada"))
        assert missing.status == "failed"
        await daemon.close()

    async def test_status_and_rpc(self, daemon_env: dict[str, Any]) -> None:
        daemon, _p, _c = make_daemon(daemon_env)
        _limits(daemon)
        daemon.missions.save_mission(_mission(daemon_env, ["a"], name="Radar"))
        text = daemon.status_text()
        assert "Missão Radar" in text and "nunca rodou" in text and "Cota:" in text and "Inbox: 0" in text
        listed = await daemon._rpc_mission_list({}, None)  # type: ignore[arg-type]  # noqa: SLF001
        assert listed[0]["mission"]["name"] == "Radar" and listed[0]["last_run"] is None
        quota = await daemon._rpc_quota_status({}, None)  # type: ignore[arg-type]  # noqa: SLF001
        assert quota["limit"] == 1000 and quota["limit_known"]
        paused = await daemon._rpc_pause({"on": True}, None)  # type: ignore[arg-type]  # noqa: SLF001
        assert paused["paused"] and daemon.pause.is_paused() and "PAUSADO" in daemon.status_text()
        await daemon._rpc_pause({"on": False}, None)  # type: ignore[arg-type]  # noqa: SLF001
        assert not daemon.pause.is_paused()
        await daemon.close()

    async def test_cron_budget_and_agent_apply(self, daemon_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
        daemon, _p, _c = make_daemon(daemon_env, replies=["pronto"])
        seen: dict[str, Any] = {}
        from orion.tui import session as session_module

        original = session_module.AgentSession.run_subagent

        async def fake_subagent(self: Any, agent: str, goal: str, context: str = "", *, origin: str = "subagent") -> Any:
            seen.update(agent=agent, origin=origin, cap=self.budget.origin_budget_usd.get("cron"))
            from orion.agents.models import AgentResult

            return AgentResult(agent_id="a1", status="ok", summary="resumo do agente", ref="r")

        monkeypatch.setattr(session_module.AgentSession, "run_subagent", fake_subagent)
        outcome = await daemon.fire(Schedule(spec="every 1h", prompt="revise", workspace=str(daemon_env["workspace"]), agent="explore", budget_usd=0.05))
        assert outcome.status == "ok" and outcome.detail == "resumo do agente"
        assert seen["agent"] == "explore" and seen["origin"] == "cron" and seen["cap"] == pytest.approx(0.05)
        monkeypatch.setattr(session_module.AgentSession, "run_subagent", original)
        await daemon.close()


class FakeBot:
    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.updates: list[list[dict[str, Any]]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        body: dict[str, Any] = {}
        if request.headers.get("content-type", "").startswith("application/json"):
            body = json.loads(request.content)
        self.requests.append((method, body))
        if method == "sendMessage":
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 7}})
        if method == "getUpdates":
            return httpx.Response(200, json={"ok": True, "result": self.updates.pop(0) if self.updates else []})
        return httpx.Response(200, json={"ok": True, "result": True})

    def sent(self) -> list[str]:
        return [b.get("text", "") for m, b in self.requests if m == "sendMessage"]


def _text(text: str, sender: int = OWNER, uid: int = 1) -> dict[str, Any]:
    return {"update_id": uid, "message": {"message_id": uid, "chat": {"id": sender}, "from": {"id": sender}, "text": text}}


def _cb(msg_id: str, action: str, uid: int = 9) -> dict[str, Any]:
    return {"update_id": uid, "callback_query": {"id": "c", "from": {"id": OWNER}, "data": f"{msg_id}:{action}", "message": {"message_id": 7}}}


def _components(daemon: OrionDaemon) -> None:
    """Componentes carregáveis sem subir os laços (o laço do Telegram giraria contra o bot falso)."""
    from orion.daemon.probe import PROFILE_COMPONENTS

    daemon.registry.allowed = PROFILE_COMPONENTS["full"]
    daemon._register_components()  # noqa: SLF001


def _tg_daemon(env: dict[str, Any], replies: list[Any] | None = None, **notify: Any) -> tuple[OrionDaemon, FakeBot, TelegramNotifier]:
    bot = FakeBot()
    tg = TelegramNotifier(TOKEN, OWNER, http=httpx.AsyncClient(transport=httpx.MockTransport(bot.handler)))
    daemon, _p, _c = make_daemon(
        env,
        replies=replies,
        notifications=NotifySettings(desktop=False, telegram=True, telegram_chat_id=OWNER, **notify),
    )
    daemon._telegram = tg  # noqa: SLF001
    daemon.router._telegram = tg  # noqa: SLF001
    daemon.bind_telegram(tg)
    return daemon, bot, tg


class TestTelegramInbound:
    async def test_other_chat_ignored_and_audited(self, daemon_env: dict[str, Any]) -> None:
        daemon, bot, tg = _tg_daemon(daemon_env)
        bot.updates = [[_text("rm -rf ~", sender=999)]]
        assert await tg.poll_once(timeout_s=0)
        assert bot.sent() == []
        log = (daemon_env["home"] / "audit.log").read_text()
        record = json.loads(log.strip().splitlines()[-1])
        assert "telegram_rejected" in log and record["detail"]["rejected"] == "chat_id" and record["detail"]["sender"] == 999
        assert TOKEN not in log
        await daemon.close()

    async def test_commands(self, daemon_env: dict[str, Any]) -> None:
        daemon, bot, tg = _tg_daemon(daemon_env)
        bot.updates = [[_text("/status", uid=1), _text("/pausar", uid=2)], [_text("/retomar", uid=3), _text("/hoje", uid=4), _text("/zzz", uid=5), _text("/start@orion_bot", uid=6)]]
        await tg.poll_once(timeout_s=0)
        assert daemon.pause.is_paused()
        await tg.poll_once(timeout_s=0)
        assert not daemon.pause.is_paused()
        sent = bot.sent()
        assert "Inbox: 0" in sent[0] and sent[1].startswith("Pausado") and sent[2].startswith("Retomado")
        assert "Daily" in sent[3] or "daily" in sent[3]
        assert sent[4].startswith("Comando desconhecido") and "/pausar" in sent[5]
        await daemon.close()

    async def test_free_text_runs_in_telegram_thread(self, daemon_env: dict[str, Any]) -> None:
        daemon, bot, tg = _tg_daemon(daemon_env, replies=["olá, Senhor. Chave: sk-or-v1-abcdefghijklmnopqrstuvwxyz0123456789"])
        _components(daemon)
        bot.updates = [[_text("tudo bem?")]]
        await tg.poll_once(timeout_s=0)
        await asyncio.gather(*list(daemon._bg))  # noqa: SLF001
        sent = bot.sent()
        assert sent and sent[-1].startswith("olá, Senhor") and "abcdefghijklmnop" not in sent[-1]
        session = daemon._tg_session  # noqa: SLF001
        assert session is not None and session.origin == "telegram"
        record = session.session_index.get(session.session_id)
        assert record is not None and record.title == "telegram" and record.kind == "thread"
        assert [origin for _at, origin in daemon.provider_calls] == ["telegram"]
        await daemon.close()

    async def test_long_reply_and_screens(self, daemon_env: dict[str, Any], tmp_path: Path) -> None:
        daemon, bot, tg = _tg_daemon(daemon_env, replies=["x" * 5000])
        screens = daemon_env["home"] / "cache" / "screens"
        screens.mkdir(parents=True)
        _components(daemon)

        async def run_turn(text: str) -> str:
            (screens / "s1.png").write_bytes(b"\x89PNG")
            return "y" * 5000

        session = await daemon.telegram_session()
        session.run_turn = run_turn  # type: ignore[method-assign]
        await daemon._telegram_prompt("printa")  # noqa: SLF001
        sent = bot.sent()
        assert "resposta longa" in sent[-1] and len(sent[-1]) < 2000
        assert "sendPhoto" in [m for m, _ in bot.requests]
        assert any(i.title.startswith("Resposta completa") for i in daemon.inbox.list())
        await daemon.close()

    async def test_presence_pending_needs_opt_in_on_telegram(self, daemon_env: dict[str, Any]) -> None:
        daemon, bot, tg = _tg_daemon(daemon_env)
        msg = OutgoingMessage(
            kind="approval",
            title="pendência",
            actions=[NotifyAction(id="approve", label="Aprovar")],
            payload={"pending_action": True, "band": "presença", "mission_id": "m"},
        )
        await daemon.router.send(msg)
        body = next(b for m, b in bot.requests if m == "sendMessage")
        assert "reply_markup" not in body and "só no terminal" in body["text"]
        bot.updates = [[_cb(msg.id, "approve")]]
        await tg.poll_once(timeout_s=0)
        item = daemon.inbox.get(msg.id)
        assert item is not None and item.status == "pending"
        await daemon.close()

        daemon2, bot2, tg2 = _tg_daemon(daemon_env | {"socket": daemon_env["socket"].with_name("d2.sock")}, telegram_allow_presence=True)
        msg2 = msg.model_copy(update={"id": "msg_presenca2"})
        await daemon2.router.send(msg2)
        bot2.updates = [[_cb(msg2.id, "approve")]]
        await tg2.poll_once(timeout_s=0)
        item2 = daemon2.inbox.get(msg2.id)
        assert item2 is not None and item2.status == "resolved" and item2.resolved_by == "telegram"
        await daemon2.close()

    async def test_nuclear_never_on_telegram(self, daemon_env: dict[str, Any]) -> None:
        daemon, bot, tg = _tg_daemon(daemon_env)
        outcome = await daemon._remote_approval(  # noqa: SLF001
            __import__("orion.core.events", fromlist=["Action"]).Action(tool="run_command", params={"command": "mkfs.ext4 /dev/sdz"}),
            3,  # type: ignore[arg-type]
            band="nuclear",
        )
        assert outcome is False
        assert "sendMessage" not in [m for m, _ in bot.requests]
        msg = OutgoingMessage(kind="approval", title="n", actions=[NotifyAction(id="approve", label="A")], payload={"band": "nuclear"})
        daemon.inbox.add(msg)
        assert await daemon._on_telegram_callback(msg.id, "approve") is False  # noqa: SLF001
        await daemon.close()

    async def test_telegram_approval_waiter_with_loop(self, daemon_env: dict[str, Any]) -> None:
        """Com o laço único ativo, ``ask`` espera o toque vindo do mesmo getUpdates."""
        daemon, bot, tg = _tg_daemon(daemon_env)
        stop = asyncio.Event()
        msg = OutgoingMessage(kind="approval", title="ok?", actions=[NotifyAction(id="approve", label="Aprovar")])
        original = bot.handler

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("getUpdates") and tg._waiters and not bot.updates:  # noqa: SLF001
                bot.updates = [[_cb(msg.id, "approve")]]
            return original(request)

        bot.handler = handler  # type: ignore[method-assign]
        tg._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))  # noqa: SLF001
        loop = asyncio.create_task(tg.run_updates(stop))
        await asyncio.sleep(0)
        from orion.notify.models import DEFAULT_DELIVERY

        answer = await tg.ask(msg, DEFAULT_DELIVERY, 5)
        stop.set()
        await asyncio.wait_for(loop, 30)
        assert answer == "approve"
        assert any(m == "editMessageText" for m, _ in bot.requests)
        await daemon.close()
