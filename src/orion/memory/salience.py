"""
O.R.I.O.N — Detector de saliência (v0.5.3 Sprint 4, ADR-050)

Determinístico e sem rede: decide **quando** o Mordomo da Memória olha a conversa, nunca o
que ele extrai. Sinais e pesos:

* pedido explícito ("lembra", "anota", "a partir de agora", "sempre que", "me chame de") =
  disparo imediato;
* correção ("não, é", "na verdade", "errado");
* primeira pessoa com preferência ou decisão ("eu prefiro", "vamos usar", "nunca", "sempre");
* entidades (caminhos, hosts, versões, nomes próprios);
* similaridade com protótipos por embedding, quando o modelo local existir (opcional).

O acumulador soma por sessão; o Mordomo roda quando a soma passa do limiar
(``settings.memory.salience_threshold``) ou num disparo imediato.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field

DEFAULT_THRESHOLD = 1.0


def _fold(text: str) -> str:
    """Minúsculas sem acento (``Não`` -> ``nao``): os padrões valem com ou sem acentuação."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


_EXPLICIT = re.compile(
    r"\b(lembr(a|e|ar|ando)( (de|que|disso))?|anot(a|e|ar)|guard(a|e) (isso|que|na memoria)|memoriz\w*|"
    r"nao esquec\w*|a partir de agora|daqui (pra|para) frente|sempre que|toda vez que|"
    r"me cham(a|e|ar) de|pode me chamar de|meu nome e|remember|from now on|call me)\b"
)
_CORRECTION = re.compile(
    r"(^|[.!?]\s*)(nao|errado|negativo)[,.!]?\s+(e|era|eh|sao|seria|foi|use|usa|quero)\b|"
    r"\bna verdade\b|\bt[aá] errad\w*|\besta errad\w*|\bcorrigindo\b|\bquis dizer\b|\bme expressei mal\b|"
    r"\bnao e (isso|assim)\b|\bactually\b"
)
_PREFERENCE = re.compile(
    r"\b(eu )?(prefiro|gosto (de|mais)|nao gosto|odeio|detesto|costumo|uso sempre|sempre uso|"
    r"nunca (use|usa|faca|faz|coloque)|sempre (use|usa|faca|faz|coloque|responda)|vamos usar|vamos de|"
    r"decidi|decidimos|escolhi|escolhemos|fica (decidido|combinado)|combinado|"
    r"(meu|minha|meus|minhas) [a-z]+ (e|sao|fica)|trabalho (com|na|no|em)|moro (em|no|na))\b"
)
_PATH = re.compile(r"(~/|/)[\w.-]+(/[\w.-]+)+")
_HOST = re.compile(r"\b[a-z0-9-]+(\.[a-z0-9-]+)+\.(com|br|io|dev|net|org|local|lan)\b")
_VERSION = re.compile(r"\b(v?\d+\.\d+(\.\d+)?|\w+ \d{1,2}(\.\d+)?)\b")
_PROPER = re.compile(r"(?<![.!?]\s)(?<!^)\b[A-ZÁÉÍÓÚÂÊÔÃÕÇ][a-záéíóúâêôãõç]{2,}\b")

WEIGHTS = {"explicit": 1.0, "correction": 0.6, "preference": 0.5, "entity": 0.1, "semantic": 0.5}
_ENTITY_CAP = 0.3


@dataclass(frozen=True)
class SalienceResult:
    """Pontuação de uma fala e por quê."""

    score: float
    immediate: bool = False
    reasons: tuple[str, ...] = ()


class SalienceDetector:
    """Pontua uma fala do Senhor (sem rede; a similaridade semântica é opcional)."""

    def __init__(self, similarity: Callable[[str], float] | None = None) -> None:
        self._similarity = similarity

    def score(self, text: str) -> SalienceResult:
        if not text.strip():
            return SalienceResult(0.0)
        folded = _fold(text)
        reasons: list[str] = []
        score = 0.0
        immediate = bool(_EXPLICIT.search(folded))
        if immediate:
            reasons.append("explicit")
            score += WEIGHTS["explicit"]
        if _CORRECTION.search(folded):
            reasons.append("correction")
            score += WEIGHTS["correction"]
        if _PREFERENCE.search(folded):
            reasons.append("preference")
            score += WEIGHTS["preference"]
        entities = (
            len(_PATH.findall(text)) + len(_HOST.findall(folded)) + len(_VERSION.findall(folded))
            + len(_PROPER.findall(text))
        )
        if entities:
            reasons.append("entity")
            score += min(entities * WEIGHTS["entity"], _ENTITY_CAP)
        if self._similarity is not None:
            try:
                similar = max(0.0, min(1.0, float(self._similarity(text))))
            except Exception:  # embeddings ausentes: só as regras
                similar = 0.0
            if similar >= 0.5:
                reasons.append("semantic")
                score += WEIGHTS["semantic"] * similar
        return SalienceResult(round(score, 3), immediate, tuple(reasons))


@dataclass
class SalienceAccumulator:
    """Soma da sessão desde a última execução do Mordomo."""

    threshold: float = DEFAULT_THRESHOLD
    detector: SalienceDetector = field(default_factory=SalienceDetector)
    total: float = 0.0
    turns: int = 0
    salient_turns: int = 0
    immediate: bool = False

    def add(self, text: str) -> SalienceResult:
        result = self.detector.score(text)
        self.total += result.score
        self.turns += 1
        if result.score > 0:
            self.salient_turns += 1
        self.immediate = self.immediate or result.immediate
        return result

    @property
    def due(self) -> bool:
        """Disparo imediato, saliência acima do limiar, ou 8 turnos com alguma saliência."""
        return self.immediate or self.total >= self.threshold or (self.turns >= 8 and self.salient_turns > 0)

    @property
    def pending(self) -> bool:
        return self.salient_turns > 0 or self.immediate

    def reset(self) -> None:
        self.total = 0.0
        self.turns = 0
        self.salient_turns = 0
        self.immediate = False
