"""
O.R.I.O.N — Memória viva da sessão (v0.5.3 Sprint 4, ADR-050)

Liga o detector de saliência, os sinais implícitos, as observações locais e o Mordomo a uma
sessão, sem que a ``AgentSession`` precise conhecer as regras:

* cada pedido do Senhor soma saliência e entra no delta; cada leitura local vira observação;
  PEP, ``/undo``, Esc + reformulação, pedidos de reescrita e edições do Senhor viram sinais;
* o Mordomo roda num loop de thread própria (sobrevive entre turnos também no modo clássico):
  disparo imediato, saliência acima do limiar, a cada 8 turnos com saliência, 2 min ocioso com
  delta pendente e no fechamento;
* o que ele aprende vira a linha ``● aprendi: ... · desfazer`` no fim do turno seguinte; no
  daemon e na voz, acumula para o cartão da daily ("hoje aprendi").
"""

from __future__ import annotations

import concurrent.futures
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from orion.agents.loop_thread import ThreadExecutor
from orion.memory.facts_store import FactsStore
from orion.memory.models import FactCategory, FactEntry, FactStatus
from orion.memory.observations import observe
from orion.memory.salience import SalienceAccumulator, SalienceDetector, _fold
from orion.memory.signals import EditWatcher, SignalStore, is_rewrite_request
from orion.memory.steward import Learned, MemorySteward, StewardModel, StewardReport

logger = logging.getLogger(__name__)

IDLE_SECONDS = 120.0
CLOSE_TIMEOUT_S = 15.0


class LiveMemory:
    """Memória que aprende durante a sessão (uma por ``AgentSession``)."""

    def __init__(
        self,
        facts: FactsStore,
        *,
        project: str | None,
        core_text: Callable[[], str],
        model: StewardModel | None,
        threshold: float = 1.0,
        enabled: bool = True,
        idle_seconds: float = IDLE_SECONDS,
        similarity: Callable[[str], float] | None = None,
    ) -> None:
        self.facts = facts
        self.enabled = enabled
        self.session_id = ""
        self.signals: SignalStore | None
        try:
            self.signals = SignalStore(facts.path)
        except Exception as exc:  # sem sinais a memória segue com falas e observações
            logger.warning("LiveMemory: sinais indisponíveis (%s).", exc)
            self.signals = None
        detector = SalienceDetector(similarity)
        self.salience = SalienceAccumulator(threshold=threshold, detector=detector)
        signals = self.signals
        self.steward = MemorySteward(
            facts,
            model,
            project=project,
            core=core_text,
            signals=(lambda last: signals.since(last)) if signals is not None else None,
            detector=detector,
        )
        if signals is not None:
            self.steward.start_signals_at(signals.last_id())
        self.edits = EditWatcher()
        self._executor = ThreadExecutor(name="orion-memory")
        self._idle_seconds = idle_seconds
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()
        self._learned: list[Learned] = []
        self._questions: list[str] = []
        self._pending: list[concurrent.futures.Future[Any]] = []
        self._obs = 0
        self._interrupted: str | None = None
        self._last_answer = False
        self.reports: list[StewardReport] = []
        self.shown: list[Learned] = []
        """Últimos fatos mostrados na linha "aprendi" (alvo do ``desfazer``)."""

    # ── Entradas ──

    def set_project(self, project: str | None) -> None:
        self.steward.project = project

    def set_org(self, org: str | None) -> None:
        self.steward.org = org

    def _signal(self, kind: str, subject: str, detail: str = "") -> None:
        if self.signals is None or not self.enabled:
            return
        try:
            self.signals.record(kind, subject, detail, self.session_id)
        except Exception:
            logger.debug("LiveMemory: sinal não gravado", exc_info=True)

    def on_user(self, text: str, index: int | None) -> None:
        """Pedido do Senhor (já gravado no transcript com ``index``)."""
        if not self.enabled:
            return
        self._cancel_timer()
        for path, diff in self.edits.check():
            self._signal("user_edit", str(path), diff)
        if self._interrupted is not None:
            self._signal("interrupt", self._interrupted[:200], f"reformulado: {text[:300]}")
            self._interrupted = None
        elif self._last_answer and is_rewrite_request(text):
            self._signal("rewrite", text[:200])
        if self.signals is not None:
            try:
                self.signals.touch_activity()
            except Exception:
                logger.debug("LiveMemory: atividade não registrada", exc_info=True)
        self.salience.add(text)
        self.steward.observe_user(text, session_id=self.session_id, index=index if index is not None else -1)
        self._last_answer = False

    def on_answer(self, text: str, index: int | None) -> None:
        if not self.enabled:
            return
        self.steward.observe_answer(text, session_id=self.session_id, index=index if index is not None else -1)
        self._last_answer = True

    def on_tool(self, tool: str, params: dict[str, Any], output: str, success: bool) -> None:
        if not self.enabled or not success:
            return
        self._obs += 1
        observation = observe(
            tool, params, output, obs_id=f"{self.session_id[:8]}.{self._obs}", session_id=self.session_id
        )
        if observation is not None:
            self.steward.observe_tool(observation)

    def agent_wrote(self, path: Path, text: str) -> None:
        self.edits.agent_wrote(path, text)

    def pep_decision(self, decision: str, subject: str) -> None:
        kind = {"always": "pep_always", "approved": "pep_approved", "denied": "pep_denied"}.get(decision)
        if kind:
            self._signal(kind, subject)

    def undone(self, subject: str) -> None:
        self._signal("undo", subject)

    def interrupted(self, text: str) -> None:
        self._interrupted = text

    # ── Mordomo ──

    def _submit(self, reason: str) -> concurrent.futures.Future[Any] | None:
        if not self.enabled or not self.steward.has_delta:
            return None
        self.salience.reset()

        async def run() -> Any:
            report = await self.steward.run(reason)
            self._collect(report)
            return report

        handle = self._executor.submit(cast(Any, run), agent_id=f"steward-{reason}-{self.steward.runs}")
        future = cast("concurrent.futures.Future[Any]", handle._future)  # noqa: SLF001
        with self._lock:
            self._pending = [f for f in self._pending if not f.done()] + [future]
        return future

    def _collect(self, report: StewardReport) -> None:
        with self._lock:
            self.reports.append(report)
            self._learned.extend(report.applied)
            self._questions.extend(report.questions)

    def end_turn(self) -> concurrent.futures.Future[Any] | None:
        """Fim de um turno: dispara se devido; senão arma o gatilho de ociosidade."""
        if not self.enabled:
            return None
        reason = "imediato" if self.salience.immediate else "saliência"
        future = self._submit(reason) if self.salience.due else None
        if future is None and self.steward.has_delta and self.salience.pending:
            self._arm_timer()
        return future

    def _arm_timer(self) -> None:
        self._cancel_timer()
        timer = threading.Timer(self._idle_seconds, lambda: self._submit("ocioso"))
        timer.daemon = True
        self._timer = timer
        timer.start()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def flush(self, timeout: float = CLOSE_TIMEOUT_S) -> None:
        """Espera as execuções em curso (testes e fechamento)."""
        with self._lock:
            pending = list(self._pending)
        for future in pending:
            try:
                future.result(timeout)
            except Exception:
                logger.debug("LiveMemory: execução do Mordomo falhou", exc_info=True)

    def close(self, timeout: float = CLOSE_TIMEOUT_S) -> None:
        """Fechamento da sessão: edições pendentes viram sinais e o Mordomo roda uma última vez."""
        self._cancel_timer()
        if self.enabled:
            for path, diff in self.edits.check():
                self._signal("user_edit", str(path), diff)
            self._submit("fechamento")
            self.flush(timeout)
        self._executor.shutdown(timeout=2.0)
        if self.signals is not None:
            self.signals.close()

    def learned_from_tool(self, fact: FactEntry) -> None:
        """Fato gravado pela tool ``memorize`` (RR-07): mesma linha "aprendi" e mesmo desfazer."""
        if fact.id is None:
            return
        with self._lock:
            self._learned.append(Learned(int(fact.id), fact.key, fact.value, fact.status, "TOOL"))

    # ── Saída ──

    def take_learned(self) -> list[Learned]:
        with self._lock:
            learned, self._learned = self._learned, []
        if learned:
            self.shown = learned
        return learned

    def take_questions(self) -> list[str]:
        with self._lock:
            questions, self._questions = self._questions, []
        return questions

    def undo_learned(self) -> list[str]:
        """``desfazer``: os últimos fatos mostrados viram DEPRECATED com ``source=user``."""
        undone: list[str] = []
        for item in self.shown:
            if self.facts.deprecate_id(item.fact_id, source="user"):
                undone.append(f"{item.key} = {item.value}")
                self._signal("learned_undo", item.key, item.value)
        self.shown = []
        return undone

    # ── Diretivas (zero token) ──

    def directives_for(self, text: str) -> list[FactEntry]:
        """Diretivas CONFIRMED com gatilho que casa com o pedido (exato, ou ``~tema`` por palavras)."""
        try:
            directives = self.facts.current(
                status=FactStatus.CONFIRMED, category=FactCategory.DIRECTIVE.value, limit=200
            )
        except Exception:
            return []
        folded = _fold(text)
        words = set(folded.split())
        matched: list[FactEntry] = []
        for fact in directives:
            trigger = (fact.trigger or "").strip()
            if not trigger:
                continue  # permanente: já está no core
            if fact.scope_ref and fact.scope_ref not in (self.steward.project, self.steward.org):
                continue
            if trigger.startswith("~"):
                topic = {w for w in _fold(trigger[1:]).split() if len(w) >= 3}
                if topic and len(topic & words) * 2 >= len(topic):
                    matched.append(fact)
            elif _fold(trigger) in folded:
                matched.append(fact)
        return matched
