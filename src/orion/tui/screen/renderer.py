"""``ScreenRenderer``: o fluxo do turno escrito na transcrição da tela cheia (ADR-043).

Herda o contrato e a lógica do :class:`StreamRenderer` (blocos concluídos, cronômetros, fila de
ferramentas, aviso de travamento). Muda só o destino: em vez de imprimir no terminal e manter um
``Rich.Live``, grava células na :class:`Transcript`; a parte viva (cauda do texto e linha de
atividade) é desenhada pela aplicação a cada quadro. Raciocínio e saída de ferramenta viram
células recolhíveis que abrem e fecham no lugar.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from rich.console import Console, ConsoleOptions, RenderableType, RenderResult
from rich.padding import Padding
from rich.segment import Segment
from rich.text import Text

from orion.tui.screen.transcript import Cell, Line, Transcript, rasterize
from orion.tui.stream_renderer import OrionMarkdown, StreamRenderer, collapse_output, marker_line
from orion.tui.theme import ORION_COLORS


def user_cell(text: str) -> Cell:
    """Pedido do Senhor: ``❯ texto`` com fundo ``sel``, sem réguas (N-05)."""
    line = Text(no_wrap=False)
    line.append("❯ ", style=f"bold {ORION_COLORS['accent_cyan']}")
    line.append(text, style=f"bold {ORION_COLORS['text_primary']}")
    return Cell("user", [Text(""), Padding(line, (0, 1, 0, 0), style=f"on {ORION_COLORS['sel']}", expand=True)])


class ScreenRenderer(StreamRenderer):
    """StreamRenderer sem ``Rich.Live``: células na transcrição e parte viva sob demanda."""

    cancel_hint = "Esc interrompe"
    reasoning_hint = "Alt+R abre"
    learned_hint = "u desfaz"
    learned_at: float | None = None
    """Quando a última linha "aprendi" apareceu (a tecla ``u`` só vale logo depois dela)."""

    def learned(self, text: str) -> None:
        super().learned(text)
        self.learned_at = time.monotonic()

    def __init__(
        self,
        console: object,
        transcript: Transcript,
        effort: Callable[[], str] = lambda: "high",
    ) -> None:
        super().__init__(console, effort=effort)  # type: ignore[arg-type]
        self.transcript = transcript
        self.on_change: Callable[[], None] | None = None
        self.status_text: str | None = None  # ``console.status(...)`` de comandos

    # ── Destino ─────────────────────────────────────────────────────

    def _notify(self) -> None:
        if self.on_change is not None:
            self.on_change()

    def _print(self, *renderables: RenderableType) -> None:
        self.transcript.add_renderables("print", *(renderables or (Text(""),)))

    def _ensure_live(self) -> None:
        self._notify()

    def busy(self) -> bool:
        """Há algo em movimento (spinner, cauda de texto, aviso de travamento)."""
        return (
            self._activity is not None
            or bool(self._buffer)
            or self.status_text is not None
            or self._stall_notice() is not None
        )

    # ── Parte viva ──────────────────────────────────────────────────

    def live_lines(self, width: int, max_lines: int) -> list[Line]:
        """Cauda do Markdown em construção (só as últimas *max_lines* linhas)."""
        if not self._buffer:
            return []
        lines = rasterize([OrionMarkdown(self._buffer)], width)
        if len(lines) > max_lines:
            lines = lines[-max_lines:]
        return lines

    def activity_renderables(self) -> list[RenderableType]:
        """Linha de atividade acima do input (spinner, aviso de travamento, status de comando)."""
        parts: list[RenderableType] = []
        if self._paused_at is not None and self._last_event is not None:
            waiting = Text(no_wrap=True)
            waiting.append("● ", style="pep_warn")
            waiting.append("Aguardando autorização do Senhor", style="pep_warn")
            return [waiting]
        if self._activity is not None:
            self._spinner.update(text=self._activity())
            parts.append(self._spinner)
            if (ticker := self.thinking_ticker()) is not None:
                parts.append(ticker)
        elif self.status_text is not None:
            self._spinner.update(text=Text(self.status_text, style="text_dim"))
            parts.append(self._spinner)
        if (notice := self._stall_notice()) is not None:
            parts.append(notice)
        return parts

    # ── Blocos recolhíveis ──────────────────────────────────────────

    def _flush_thinking(self) -> None:
        if self._thinking_started is None:
            return
        elapsed = time.monotonic() - self._thinking_started
        self._thinking_started = None
        self._activity = None
        if not self._reasoning.strip():
            return
        self.last_reasoning = self._reasoning
        if self.is_short_reasoning(self._reasoning, elapsed):
            return
        self._start_block("thinking")
        self.transcript.add(self.thinking_cell(self._reasoning, elapsed))

    def thinking_cell(self, reasoning: str, elapsed: float | None) -> Cell:
        text = "\n".join(row for row in reasoning.rstrip().splitlines() if row.strip())
        return Cell(
            "thinking",
            [self.reasoning_header(reasoning, elapsed, opened=False)],
            expanded=[
                self.reasoning_header(reasoning, elapsed, opened=True),
                Guided(Text(text, style="text_dim")),
            ],
        )

    def _print_output(self, output: str, label: str = "", success: bool = True) -> None:
        if not output.strip():
            return
        self.last_output = output
        self.last_output_label = f"{'✔' if success else '✖'} {label}" if label else ""
        head, tail, hidden = collapse_output(output)
        if not hidden:
            self.transcript.add_renderables("output", *[self._guide_text(t) for t in head])
            return
        note = Text(no_wrap=True)
        note.append("  │ ", style="rule")
        note.append(f"+{hidden} linhas ocultas", style="accent_blue")
        note.append("  ·  Alt+E abre", style="faint")
        body = [*(self._guide_text(t) for t in head), note, *(self._guide_text(t) for t in tail)]
        full = [self._guide_text(t) for t in output.rstrip("\n").splitlines()]
        closing = Text("  │ ", style="rule")
        closing.append("Alt+E fecha", style="faint")
        self.transcript.add(Cell("output", body, expanded=[*full, closing]))

    @staticmethod
    def _guide_text(text: str, style: str = "text_dim") -> Text:
        line = Text(no_wrap=True, overflow="ellipsis")
        line.append("  │ ", style="rule")
        line.append(text, style=style)
        return line

    def _guide(self, text: str, style: str = "text_dim") -> None:
        self.transcript.add_renderables("print", self._guide_text(text, style))

    # ── Histórico (CA-26) ───────────────────────────────────────────

    def history_user(self, text: str) -> None:
        self.transcript.add(user_cell(text))
        self._last_block = "user"

    def history_reasoning(self, text: str) -> None:
        self.last_reasoning = text
        self._start_block("thinking")
        self.transcript.add(self.thinking_cell(text, None))

    def history_marker(self, kind: str, label: str, text: str = "") -> None:
        """Marca de compactação, ou bloco recolhido (contexto herdado, nota) que abre no lugar."""
        self._start_block(kind)
        if not text.strip() or kind in ("compacted", "thread"):
            self.transcript.add_renderables("marker", marker_line(kind, label))
            return
        body = [self._guide_text(row) for row in text.rstrip().splitlines()]
        self.transcript.add(
            Cell("marker", [marker_line(kind, label)], expanded=[marker_line(kind, label, opened=True), *body])
        )

    def expand_reasoning(self) -> None:
        if self.transcript.toggle_last("thinking") is None:
            self.transcript.add_renderables("notice", Text("Nenhum raciocínio nesta sessão.", style="text_dim"))

    def expand_output(self) -> None:
        cell = self.transcript.last("output")
        if cell is None or not cell.collapsible:
            self.transcript.add_renderables(
                "notice", Text("Nenhuma saída recolhida nesta sessão.", style="text_dim")
            )
            return
        self.transcript.toggle(cell)


class Guided:
    """Texto que quebra na largura com o guia ``  │ `` em toda linha (raciocínio aberto)."""

    PREFIX = "  │ "

    def __init__(self, text: Text) -> None:
        self.text = text

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        inner = options.update_width(max(options.max_width - len(self.PREFIX), 10))
        for line in console.render_lines(self.text, inner, pad=False):
            yield Segment(self.PREFIX, console.get_style("rule"))
            yield from line
            yield Segment.line()

