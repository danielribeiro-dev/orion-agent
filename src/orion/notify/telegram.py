"""Canal Telegram do daemon via Bot API (ADR-032, ADR-057).

Nunca registra o token, nem em log nem em mensagens de exceção. Só o dono (``chat_id``) pode
responder um botão ou mandar texto; outro remetente é ignorado e entregue ao ``on_rejected`` (o
daemon audita). Aprovação NUCLEAR remota é proibida e recusada antes, no roteador.

Com o daemon ligado há **um único** laço de ``getUpdates`` (:meth:`TelegramNotifier.run_updates`):
dois long polls no mesmo bot dão HTTP 409. Esse laço despacha mensagens e toques em botões; um
``ask`` em andamento só espera o seu toque. Sem o laço, ``ask`` faz o próprio polling (modo antigo).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import stat
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from orion.notify.models import Delivery, OutgoingMessage

logger = logging.getLogger(__name__)

_MAX_TEXT = 4000
_LONG_POLL_S = 25


def load_telegram_token(home: Path) -> str | None:
    """Token do env ``ORION_TELEGRAM_TOKEN`` ou de ``home/secrets/telegram_token`` (modo 0600)."""
    env = os.environ.get("ORION_TELEGRAM_TOKEN", "").strip()
    if env:
        return env
    path = Path(home) / "secrets" / "telegram_token"
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except OSError:
        return None
    if mode & 0o077:
        logger.warning(
            "arquivo de token do Telegram ignorado: permissões %s (exigido 0600)", oct(mode)
        )
        return None
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return token or None


class _RedactFilter(logging.Filter):
    """Remove o token de registros de ``httpx``/``httpcore`` (a URL da Bot API o contém)."""

    def __init__(self, token: str) -> None:
        super().__init__()
        self._token = token

    def filter(self, record: logging.LogRecord) -> bool:
        if self._token in record.getMessage():
            record.msg = record.getMessage().replace(self._token, "***")
            record.args = None
        return True


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


@dataclass(frozen=True)
class IncomingText:
    """Texto do dono recebido pelo bot."""

    chat_id: int
    text: str
    message_id: int | None = None


@dataclass
class _Waiter:
    msg: OutgoingMessage
    message_id: int
    future: asyncio.Future[str]


MessageHandler = Callable[[IncomingText], Awaitable[None]]
CallbackHandler = Callable[[str, str], Awaitable[bool]]
RejectHandler = Callable[[str, int | None], None]


class TelegramNotifier:
    """Envio e aprovação por botões inline."""

    @property
    def chat_id(self) -> int:
        return self._chat_id

    def __init__(
        self,
        token: str,
        chat_id: int,
        *,
        http: httpx.AsyncClient | None = None,
        base_url: str = "https://api.telegram.org",
    ) -> None:
        self._token = token
        self._chat_id = chat_id
        self._http = http or httpx.AsyncClient()
        self._owns_http = http is None
        self._base = f"{base_url.rstrip('/')}/bot{token}"
        self._offset = 0
        self._waiters: dict[str, _Waiter] = {}
        self._loop_active = False
        self._closed = False
        self.on_message: MessageHandler | None = None
        self.on_callback: CallbackHandler | None = None
        self.on_rejected: RejectHandler | None = None
        redact = _RedactFilter(token)
        for name in ("httpx", "httpcore"):
            logging.getLogger(name).addFilter(redact)

    async def aclose(self) -> None:
        self._closed = True
        if self._owns_http:
            await self._http.aclose()

    async def _call(
        self, method: str, payload: dict[str, Any], *, timeout_s: float = 15.0
    ) -> dict[str, Any] | None:
        """Chamada à Bot API; qualquer falha vira None (nunca levanta, nunca vaza o token)."""
        try:
            resp = await self._http.post(
                f"{self._base}/{method}", json=payload, timeout=timeout_s
            )
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("telegram %s falhou: %s", method, type(exc).__name__)
            return None
        if resp.status_code != 200 or not isinstance(data, dict) or not data.get("ok"):
            logger.warning("telegram %s recusado: HTTP %s", method, resp.status_code)
            return None
        return data

    @staticmethod
    def _text(msg: OutgoingMessage) -> str:
        text = msg.title if not msg.body else f"{msg.title}\n\n{msg.body}"
        return _truncate(text, _MAX_TEXT)

    async def send(self, msg: OutgoingMessage, delivery: Delivery) -> int | None:
        """Envia a mensagem; devolve o ``message_id`` do Telegram ou None em falha."""
        payload: dict[str, Any] = {
            "chat_id": self._chat_id,
            "text": self._text(msg),
            "disable_notification": delivery.silent,
        }
        if msg.actions:
            payload["reply_markup"] = {
                "inline_keyboard": [
                    [
                        {"text": a.label, "callback_data": f"{msg.id}:{a.id}"}
                        for a in msg.actions
                    ]
                ]
            }
        data = await self._call("sendMessage", payload)
        if data is None:
            return None
        result = data.get("result")
        if isinstance(result, dict) and isinstance(result.get("message_id"), int):
            return int(result["message_id"])
        return None

    async def send_text(self, text: str, *, silent: bool = False) -> int | None:
        msg = OutgoingMessage(title=_truncate(text, _MAX_TEXT))
        return await self.send(msg, Delivery(silent=silent))

    async def send_chat_action(self, action: str = "typing") -> None:
        """Indicador de atividade ("digitando..."); falha é silenciosa (``_call`` já registra)."""
        await self._call("sendChatAction", {"chat_id": self._chat_id, "action": action}, timeout_s=10.0)

    async def send_photo(self, path: Path, caption: str = "") -> bool:
        """``sendPhoto`` multipart (screenshot do ORION). Falha vira False, nunca levanta."""
        try:
            data = Path(path).read_bytes()
        except OSError:
            return False
        try:
            resp = await self._http.post(
                f"{self._base}/sendPhoto",
                data={"chat_id": str(self._chat_id), "caption": _truncate(caption, 1000)},
                files={"photo": (Path(path).name, data, "image/png")},
                timeout=60,
            )
            body = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("telegram sendPhoto falhou: %s", type(exc).__name__)
            return False
        return resp.status_code == 200 and isinstance(body, dict) and bool(body.get("ok"))

    # ------------------------------------------------------------------ updates

    async def poll_once(self, timeout_s: int = _LONG_POLL_S) -> bool:
        """Um ``getUpdates`` (mensagens e botões); False em erro HTTP."""
        data = await self._call(
            "getUpdates",
            {"offset": self._offset, "timeout": timeout_s, "allowed_updates": ["callback_query", "message"]},
            timeout_s=timeout_s + 10,
        )
        if data is None:
            return False
        updates = data.get("result")
        for upd in updates if isinstance(updates, list) else []:
            if not isinstance(upd, dict):
                continue
            uid = upd.get("update_id")
            if isinstance(uid, int):
                self._offset = max(self._offset, uid + 1)
            try:
                if isinstance(upd.get("callback_query"), dict):
                    await self._dispatch_callback(upd["callback_query"])
                elif isinstance(upd.get("message"), dict):
                    await self._dispatch_message(upd["message"])
            except Exception:  # um update ruim nunca derruba o laço
                logger.exception("telegram: falha ao tratar update")
        return True

    async def run_updates(self, stop: asyncio.Event, *, backoff_s: float = 5.0) -> None:
        """Laço único de ``getUpdates`` até *stop* (o daemon chama). Zero chamadas a modelo."""
        self._loop_active = True
        try:
            while not stop.is_set() and not self._closed:
                ok = await self.poll_once()
                await asyncio.sleep(0)  # transporte sem IO real (ou resposta instantânea) não monopoliza o laço
                if not ok and not stop.is_set():
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(stop.wait(), timeout=backoff_s)
        finally:
            self._loop_active = False

    def _reject(self, reason: str, sender: int | None) -> None:
        logger.info("telegram: remetente %s ignorado (%s)", sender, reason)
        if self.on_rejected is not None:
            with contextlib.suppress(Exception):
                self.on_rejected(reason, sender)

    async def _dispatch_message(self, message: dict[str, Any]) -> None:
        chat = message.get("chat")
        sender = message.get("from")
        chat_id = chat.get("id") if isinstance(chat, dict) else None
        sender_id = sender.get("id") if isinstance(sender, dict) else None
        if chat_id != self._chat_id or sender_id != self._chat_id:
            self._reject("chat_id", sender_id if isinstance(sender_id, int) else None)
            return
        text = message.get("text")
        if not isinstance(text, str) or not text.strip() or self.on_message is None:
            return
        mid = message.get("message_id")
        await self.on_message(IncomingText(chat_id=self._chat_id, text=text.strip(), message_id=mid if isinstance(mid, int) else None))

    async def _dispatch_callback(self, cb: dict[str, Any]) -> None:
        sender = cb.get("from")
        sender_id = sender.get("id") if isinstance(sender, dict) else None
        data = cb.get("data")
        if sender_id != self._chat_id:
            self._reject("chat_id", sender_id if isinstance(sender_id, int) else None)
            return
        if not isinstance(data, str) or ":" not in data:
            return
        msg_id, action_id = data.rsplit(":", 1)
        waiter = self._waiters.get(msg_id)
        if waiter is not None:
            if action_id not in {a.id for a in waiter.msg.actions} or waiter.future.done():
                return
            await self._call("answerCallbackQuery", {"callback_query_id": cb.get("id")})
            await self._mark_decided(waiter.msg, waiter.message_id, action_id)
            waiter.future.set_result(action_id)
            return
        handled = False
        if self.on_callback is not None:
            handled = await self.on_callback(msg_id, action_id)
        await self._call(
            "answerCallbackQuery",
            {"callback_query_id": cb.get("id"), **({} if handled else {"text": "Item já resolvido ou expirado."})},
        )
        message = cb.get("message")
        if handled and isinstance(message, dict) and isinstance(message.get("message_id"), int):
            await self._call(
                "editMessageReplyMarkup",
                {"chat_id": self._chat_id, "message_id": message["message_id"], "reply_markup": {"inline_keyboard": []}},
            )

    async def _mark_decided(self, msg: OutgoingMessage, message_id: int, action_id: str) -> None:
        label = next((a.label for a in msg.actions if a.id == action_id), action_id)
        await self._call(
            "editMessageText",
            {
                "chat_id": self._chat_id,
                "message_id": message_id,
                "text": _truncate(f"{self._text(msg)}\n\nDecisão: {label}", _MAX_TEXT),
                "reply_markup": {"inline_keyboard": []},
            },
        )

    async def ask(self, msg: OutgoingMessage, delivery: Delivery, timeout_s: float) -> str | None:
        """Envia e espera o toque do dono num botão; None no TTL ou em erro HTTP."""
        message_id = await self.send(msg, delivery)
        if message_id is None:
            return None
        if self._loop_active:
            future: asyncio.Future[str] = asyncio.get_running_loop().create_future()
            self._waiters[msg.id] = _Waiter(msg, message_id, future)
            try:
                return await asyncio.wait_for(future, timeout=timeout_s)
            except TimeoutError:
                return None
            finally:
                self._waiters.pop(msg.id, None)
        deadline = time.monotonic() + timeout_s
        prefix = f"{msg.id}:"
        valid = {a.id: a for a in msg.actions}
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            poll = max(1, min(_LONG_POLL_S, int(remaining)))
            data = await self._call(
                "getUpdates",
                {
                    "offset": self._offset,
                    "timeout": poll,
                    "allowed_updates": ["callback_query"],
                },
                timeout_s=poll + 10,
            )
            if data is None:
                return None
            updates = data.get("result")
            for upd in updates if isinstance(updates, list) else []:
                if not isinstance(upd, dict):
                    continue
                uid = upd.get("update_id")
                if isinstance(uid, int):
                    self._offset = max(self._offset, uid + 1)
                cb = upd.get("callback_query")
                if not isinstance(cb, dict):
                    continue
                sender = cb.get("from")
                cb_data = cb.get("data")
                if (
                    not isinstance(sender, dict)
                    or sender.get("id") != self._chat_id
                    or not isinstance(cb_data, str)
                    or not cb_data.startswith(prefix)
                ):
                    continue
                action_id = cb_data[len(prefix) :]
                if action_id not in valid:
                    continue
                await self._call("answerCallbackQuery", {"callback_query_id": cb.get("id")})
                await self._call(
                    "editMessageText",
                    {
                        "chat_id": self._chat_id,
                        "message_id": message_id,
                        "text": _truncate(
                            f"{self._text(msg)}\n\nDecisão: {valid[action_id].label}", _MAX_TEXT
                        ),
                        "reply_markup": {"inline_keyboard": []},
                    },
                )
                return action_id
