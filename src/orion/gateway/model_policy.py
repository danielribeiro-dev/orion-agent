"""Política de modelos por função (ADR-053, v0.5.3 Sprint 4.1).

Mordomo (``memory``), classificador de risco (``classifier``) e subagents (``subagent``; ``loop``,
``cron`` e ``daemon`` herdam) resolvem o modelo por uma **cadeia** ordenada:

* ``billing = "free"``: só ``:free`` ou local. Invariante: nenhuma dessas funções chama modelo pago.
* ``billing = "paid"``: cadeia paga padrão, com a cadeia free como reserva no fim.
* ``models.roles.<função>`` sobrescreve a cadeia padrão.

Cada candidato passa por filtros: ID conhecido (registro ou catálogo), chave do provider, fora do
catálogo (``gone``), em cooldown depois de 429, capacidade da função e, em modo free, custo zero.
O modelo principal (``model``) fica fora desta política.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from orion.gateway.catalog import ModelCatalog
from orion.gateway.errors import GatewayError, ProviderAPIError, RateLimitError
from orion.gateway.models import ComplexityTier, ModelSpec
from orion.gateway.registry import ModelRegistry
from orion.settings.models import ModelRoles

logger = logging.getLogger(__name__)

Role = Literal["memory", "classifier", "subagent"]
Billing = Literal["free", "paid"]
LinkState = Literal["ok", "gone", "cooldown", "no_key", "paid_in_free", "unknown_id", "incapable"]

#: Origens do ledger que usam a cadeia de cada função.
ORIGIN_ROLE: dict[str, Role] = {
    "memory": "memory",
    "classifier": "classifier",
    "subagent": "subagent",
    "loop": "subagent",
    "cron": "subagent",
    "daemon": "subagent",
}

COOLDOWN = timedelta(minutes=10)

# Cadeias free verificadas no catálogo de 20/11/2026. Critério de durabilidade: família Google ou
# NVIDIA, sem "preview", 3+ meses no catálogo, com tools. Ordem medida pela avaliação ao vivo de
# 20/11/2026 (CA-37, raciocínio desligado): Nemotron 3.5 Super VL acertou 6/6 no Mordomo (p50 1,0 s),
# Nemotron 3.5 Lightning 8/8 no classificador (p50 0,8 s); as Gemma 4 deram 429 em todas as chamadas
# (saturadas) e ficam como reserva no fim.
FREE_CHAINS: dict[Role, list[str]] = {
    "memory": [
        "nvidia/nemotron-3.5-super-vl:free",
        "nvidia/nemotron-3.5-lightning:free",
        "google/gemma-4-31b-it:free",
        "google/gemma-4-26b-a4b-it:free",
    ],
    "classifier": [
        "nvidia/nemotron-3.5-lightning:free",
        "nvidia/nemotron-3.5-super-vl:free",
        "google/gemma-4-26b-a4b-it:free",
    ],
}
FREE_SUBAGENT: dict[ComplexityTier, list[str]] = {
    ComplexityTier.FAST: ["nvidia/nemotron-3.5-lightning:free", "google/gemma-4-26b-a4b-it:free"],
    ComplexityTier.BALANCED: ["nvidia/nemotron-3.5-super-vl:free", "google/gemma-4-31b-it:free"],
    ComplexityTier.HEAVY: ["nvidia/nemotron-3-ultra-550b-a55b:free", "nvidia/nemotron-3.5-super-vl:free"],
}
PAID_CHAINS: dict[Role, list[str]] = {
    "memory": ["anthropic/claude-haiku-5.5", "deepseek/deepseek-v4.1-flash"],
    "classifier": ["anthropic/claude-haiku-5.5", "deepseek/deepseek-v4.1-flash"],
}
PAID_SUBAGENT: dict[ComplexityTier, list[str]] = {
    ComplexityTier.FAST: ["anthropic/claude-haiku-5.5"],
    ComplexityTier.BALANCED: ["anthropic/claude-sonnet-5.5"],
    ComplexityTier.HEAVY: ["anthropic/claude-opus-5.5"],
}
#: Com ``ANTHROPIC_API_KEY`` os nativos passam à frente em modo pago (ADR-020).
NATIVE: dict[Role | ComplexityTier, str] = {
    "memory": "claude-haiku-5-5",
    "classifier": "claude-haiku-5-5",
    ComplexityTier.FAST: "claude-haiku-5-5",
    ComplexityTier.BALANCED: "claude-sonnet-5-5",
    ComplexityTier.HEAVY: "claude-opus-5-5",
}

_INVALID_ID_MARKERS = ("not a valid model id", "no endpoints found", "model not found", "is not a valid model")


class ChainExhausted(GatewayError):
    """Todos os candidatos de uma função falharam ou estão indisponíveis (ADR-053)."""


@dataclass(frozen=True)
class ChainLink:
    """Um candidato da cadeia e por que ele serve (``ok``) ou não."""

    model_id: str
    state: LinkState
    spec: ModelSpec | None = None
    until: datetime | None = None

    @property
    def usable(self) -> bool:
        return self.state == "ok" and self.spec is not None


def is_invalid_model_error(exc: BaseException) -> bool:
    """400/404 do provider dizendo que o ID não existe (modelo aposentado ou renomeado)."""
    if not isinstance(exc, ProviderAPIError) or exc.status_code not in (400, 404):
        return False
    text = str(exc).lower()
    return any(marker in text for marker in _INVALID_ID_MARKERS)


class ModelPolicy:
    """Cadeias de modelos por função, com cooldown compartilhado entre funções."""

    def __init__(
        self,
        registry: ModelRegistry,
        *,
        available: Callable[[ModelSpec], bool],
        billing: Billing = "paid",
        roles: ModelRoles | None = None,
        catalog: ModelCatalog | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.registry = registry
        self.catalog = catalog
        self._available = available
        self.billing: Billing = billing
        self.roles = roles or ModelRoles()
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._cooldown: dict[str, datetime] = {}
        self._gone: set[str] = set()
        self.last_error: dict[str, str] = {}

    def configure(self, *, billing: Billing, roles: ModelRoles) -> None:
        self.billing = billing
        self.roles = roles

    # ── Cadeias ──

    def configured(self, role: Role, tier: ComplexityTier | None = None) -> list[str]:
        """IDs da cadeia na ordem, antes dos filtros (settings > padrão do billing)."""
        if role == "subagent":
            tier = tier or ComplexityTier.BALANCED
            custom = self.roles.subagent.get(tier.value, [])
            free = FREE_SUBAGENT[tier]
            paid = [NATIVE[tier], *PAID_SUBAGENT[tier]]
        else:
            custom = self.roles.memory if role == "memory" else self.roles.classifier
            free = FREE_CHAINS[role]
            paid = [NATIVE[role], *PAID_CHAINS[role]]
        if custom:
            ids = list(custom)
        elif self.billing == "free":
            ids = list(free)
        else:
            ids = [*paid, *free]
        return list(dict.fromkeys(ids))

    def resolve(self, model_id: str) -> ModelSpec | None:
        """Spec do registro ou, para ID só do catálogo, spec dinâmica (registrada para o ledger)."""
        spec = self.registry.get(model_id)
        if spec is None and self.catalog is not None:
            spec = self.catalog.spec_for(model_id)
            if spec is not None:
                self.registry.add(spec)
        return spec

    def inspect(self, role: Role, tier: ComplexityTier | None = None) -> list[ChainLink]:
        """Cada candidato com o seu estado (para o ``/doctor`` e para escolher)."""
        now = self._clock()
        links: list[ChainLink] = []
        for model_id in self.configured(role, tier):
            spec = self.resolve(model_id)
            links.append(self._judge(role, model_id, spec, now))
        return links

    def judge(self, role: Role, model_id: str, spec: ModelSpec | None) -> ChainLink:
        """Estado de um candidato agora (público para o router e o gateway de agentes)."""
        return self._judge(role, model_id, spec, self._clock())

    def _judge(self, role: Role, model_id: str, spec: ModelSpec | None, now: datetime) -> ChainLink:
        if spec is None:
            return ChainLink(model_id, "unknown_id")
        if self.billing == "free" and not (spec.is_free or spec.is_local):
            return ChainLink(model_id, "paid_in_free", spec)
        if model_id in self._gone or (
            self.catalog is not None and not spec.is_local and self.catalog.status(model_id) == "gone"
        ):
            return ChainLink(model_id, "gone", spec)
        with self._lock:
            until = self._cooldown.get(model_id)
        if until is not None and until > now:
            return ChainLink(model_id, "cooldown", spec, until)
        if not self._capable(role, spec):
            return ChainLink(model_id, "incapable", spec)
        if not self._available(spec):
            return ChainLink(model_id, "no_key", spec)
        return ChainLink(model_id, "ok", spec)

    @staticmethod
    def _capable(role: Role, spec: ModelSpec) -> bool:
        if role == "subagent":
            return spec.supports_tool_use
        if role == "memory":
            return spec.supports_json or spec.supports_tool_use
        return True

    def chain(self, role: Role, tier: ComplexityTier | None = None) -> list[ModelSpec]:
        """Só os candidatos utilizáveis agora, na ordem."""
        return [link.spec for link in self.inspect(role, tier) if link.usable and link.spec is not None]

    def has_model(self, role: Role, tier: ComplexityTier | None = None) -> bool:
        return bool(self.chain(role, tier))

    # ── Falhas ──

    def report_failure(self, role: Role | str, model_id: str, exc: BaseException) -> str:
        """Registra a falha de um candidato e devolve o motivo curto (``429``, ``gone``, ``erro``)."""
        key = ORIGIN_ROLE.get(role, role) if isinstance(role, str) else role
        if isinstance(exc, RateLimitError):
            with self._lock:
                self._cooldown[model_id] = self._clock() + COOLDOWN
            reason = "429"
        elif is_invalid_model_error(exc):
            with self._lock:
                self._gone.add(model_id)
            if self.catalog is not None:
                self.catalog.mark_gone(model_id)
            reason = "gone"
        else:
            reason = "erro"
        self.last_error[str(key)] = f"{model_id}: {reason} ({str(exc)[:120]})"
        logger.info("ModelPolicy[%s]: %s falhou (%s)", key, model_id, reason)
        return reason

    def report_success(self, role: Role | str) -> None:
        key = ORIGIN_ROLE.get(role, role) if isinstance(role, str) else role
        self.last_error.pop(str(key), None)

    def cooldown_until(self, model_id: str) -> datetime | None:
        with self._lock:
            until = self._cooldown.get(model_id)
        return until if until is not None and until > self._clock() else None
