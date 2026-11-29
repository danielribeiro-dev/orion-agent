"""Transcrição da tela cheia como lista de células (ADR-043).

Cada célula guarda renderables Rich (não texto já impresso): a largura muda e as linhas são
refeitas (reflow), um bloco recolhido abre no lugar, e só a parte visível é desenhada. As linhas
de cada célula ficam em cache por largura e estado; a tela soma alturas e recorta de baixo para cima.
"""

from __future__ import annotations

import io
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from prompt_toolkit.formatted_text import StyleAndTextTuples
from rich.console import Console, Group, RenderableType
from rich.style import Style
from rich.text import Text

from orion.tui.theme import get_orion_theme

Line = StyleAndTextTuples

_consoles: dict[int, Console] = {}


def render_console(width: int) -> Console:
    """Console de rasterização (sem terminal) com o tema do ORION, um por largura."""
    console = _consoles.get(width)
    if console is None:
        console = Console(
            file=io.StringIO(),
            theme=get_orion_theme(),
            force_terminal=True,
            color_system="truecolor",
            width=max(width, 10),
            legacy_windows=False,
        )
        _consoles[width] = console
    return console


_style_cache: dict[Style | None, str] = {}


def pt_style(style: Style | None) -> str:
    """Estilo Rich → string de estilo do prompt_toolkit (cor exata, negrito, itálico...)."""
    cached = _style_cache.get(style)
    if cached is not None:
        return cached
    parts: list[str] = []
    if style is not None:
        if style.color is not None and not style.color.is_default:
            parts.append(style.color.get_truecolor().hex)
        if style.bgcolor is not None and not style.bgcolor.is_default:
            parts.append("bg:" + style.bgcolor.get_truecolor().hex)
        for attr in ("bold", "italic", "underline", "strike", "reverse"):
            value = getattr(style, attr)
            if value is True:
                parts.append(attr)
            elif value is False:
                parts.append("no" + attr)
    result = " ".join(parts)
    _style_cache[style] = result
    return result


def rasterize(renderables: Sequence[RenderableType], width: int) -> list[Line]:
    """Renderiza na largura dada e converte cada linha em fragmentos do prompt_toolkit."""
    if not renderables:
        return []
    console = render_console(width)
    target: RenderableType = renderables[0] if len(renderables) == 1 else Group(*renderables)
    lines = console.render_lines(target, console.options.update_width(width), pad=False)
    out: list[Line] = []
    for segments in lines:
        out.append([(pt_style(seg.style), seg.text) for seg in segments if seg.text and not seg.control])
    return out


def plain(lines: Iterable[Line]) -> str:
    """Texto puro das linhas (testes, busca, despejo no scrollback)."""
    return "\n".join("".join(frag[1] for frag in line).rstrip() for line in lines)


@dataclass(eq=False)
class Cell:
    """Um bloco da conversa: pedido, raciocínio, texto, ferramenta, saída, aviso..."""

    kind: str
    body: Sequence[RenderableType]
    expanded: Sequence[RenderableType] | None = None
    """Versão aberta (blocos recolhíveis); ``None``: a célula não recolhe."""
    collapsed: bool = True
    meta: dict[str, Any] = field(default_factory=dict)
    build: Callable[[], list[Cell]] | None = None
    """Célula adiada (histórico, CA-26): vira as células reais quando entra na janela."""
    estimate: Callable[[int], int] | None = None
    """Altura aproximada de uma célula adiada, por largura."""
    serial: int = 0
    """Ordem de chegada; células montadas de um adiado herdam o número dele."""
    _cache: dict[tuple[int, bool], list[Line]] = field(default_factory=dict, repr=False)
    """Linhas por (largura, aberto)."""

    @property
    def collapsible(self) -> bool:
        return self.expanded is not None

    def toggle(self) -> bool:
        """Abre ou fecha no lugar; devolve o novo estado (True = recolhido)."""
        if self.expanded is None:
            return self.collapsed
        self.collapsed = not self.collapsed
        return self.collapsed

    def renderables(self, expand: bool = False) -> Sequence[RenderableType]:
        if self.expanded is not None and (expand or not self.collapsed):
            return self.expanded
        return self.body

    @property
    def deferred(self) -> bool:
        return self.build is not None

    def lines(self, width: int, expand: bool = False) -> list[Line]:
        return self.lines_for(width, expand or not self.collapsed)

    def lines_for(self, width: int, opened: bool) -> list[Line]:
        """Linhas num estado explícito (aberto/fechado), usadas também para medir o abre/fecha."""
        key = (width, opened)
        cached = self._cache.get(key)
        if cached is None:
            renderables = self.expanded if opened and self.expanded is not None else self.body
            cached = rasterize(renderables, width)
            if len(self._cache) > 8:
                self._cache.clear()
            self._cache[key] = cached
        return cached

    def invalidate(self) -> None:
        self._cache.clear()


class Transcript:
    """Lista de células com trava (a sessão pode escrever de outras threads) e aviso de mudança."""

    def __init__(self) -> None:
        self.cells: list[Cell] = []
        self._lock = threading.RLock()
        self.on_change: Callable[[], None] | None = None
        self.version = 0
        self.toggled = False
        """A última mudança foi abrir/fechar um bloco (não conta como conteúdo novo)."""
        self.toggled_cells: list[Cell] = []
        """Blocos abertos/fechados desde o último quadro (a tela mede a diferença de altura)."""
        self._serial = 0

    def _changed(self, toggled: bool = False) -> None:
        self.toggled = toggled
        self.version += 1
        if self.on_change is not None:
            self.on_change()

    def add(self, cell: Cell) -> Cell:
        with self._lock:
            self._serial += 1
            cell.serial = self._serial
            self.cells.append(cell)
        self._changed()
        return cell

    @property
    def last_serial(self) -> int:
        return self._serial

    def add_deferred(self, build: Callable[[], list[Cell]], estimate: Callable[[int], int]) -> Cell:
        """Bloco do histórico montado só quando a janela chega nele (CA-26: abre em < 300 ms)."""
        return self.add(Cell("history", [], build=build, estimate=estimate))

    def materialize(self, cell: Cell) -> list[Cell]:
        """Troca uma célula adiada pelas células reais, no mesmo lugar."""
        build = cell.build
        if build is None:
            return [cell]
        built = build()
        for item in built:
            item.serial = cell.serial
        with self._lock:
            for position, current in enumerate(self.cells):
                if current is cell:
                    self.cells[position : position + 1] = built
                    break
        cell.build = None
        return built

    def materialize_all(self) -> None:
        """Monta tudo (Ctrl+O busca, despejo no scrollback)."""
        for cell in self.snapshot():
            if cell.deferred:
                self.materialize(cell)

    def add_renderables(self, kind: str, *renderables: RenderableType, **meta: Any) -> Cell:
        return self.add(Cell(kind, list(renderables) or [Text("")], meta=dict(meta)))

    def clear(self) -> None:
        with self._lock:
            self.cells.clear()
        self._changed()

    def last(self, kind: str) -> Cell | None:
        with self._lock:
            for cell in reversed(self.cells):
                if cell.kind == kind:
                    return cell
        return None

    def toggle_last(self, kind: str) -> Cell | None:
        cell = self.last(kind)
        if cell is not None and cell.collapsible:
            self.toggle(cell)
        return cell

    def toggle(self, cell: Cell) -> None:
        if cell.collapsible:
            cell.toggle()
            self.toggled_cells.append(cell)
            self._changed(toggled=True)

    def take_toggled(self) -> list[Cell]:
        taken, self.toggled_cells = self.toggled_cells, []
        return taken

    def snapshot(self) -> list[Cell]:
        with self._lock:
            return list(self.cells)

    def total_lines(self, width: int, expand: bool = False) -> int:
        self.materialize_all()
        return sum(len(cell.lines(width, expand)) for cell in self.snapshot())

    def all_lines(self, width: int, expand: bool = False) -> list[Line]:
        """Todas as linhas (transcrição completa, busca e despejo no scrollback)."""
        self.materialize_all()
        out: list[Line] = []
        for cell in self.snapshot():
            out.extend(cell.lines(width, expand))
        return out

    def window(
        self,
        width: int,
        height: int,
        offset: int,
        tail: list[Line] | None = None,
        expand: bool = False,
    ) -> tuple[list[Line], list[Cell | None], int]:
        """As *height* linhas que terminam *offset* linhas acima do fim (0 = segue o fim).

        Devolve as linhas, a célula de cada linha (para o clique) e o total de linhas. *tail* são
        as linhas da parte viva (não ficam em cache), sempre depois da última célula. Células
        adiadas acima da janela entram no total pela estimativa, sem serem montadas.
        """
        tail = tail or []
        need = height + offset
        lines: list[Line] = list(tail[-need:]) if need else []
        owners: list[Cell | None] = [None] * len(lines)
        total = len(tail)
        cells = self.snapshot()
        index = len(cells) - 1
        while index >= 0:
            cell = cells[index]
            if cell.deferred:
                if len(lines) < need:
                    built = self.materialize(cell)
                    cells[index : index + 1] = built
                    index += len(built) - 1
                    continue
                total += cell.estimate(width) if cell.estimate is not None else 1
                index -= 1
                continue
            cell_lines = cell.lines(width, expand)
            total += len(cell_lines)
            if len(lines) < need:
                take = cell_lines[-(need - len(lines)):] if need - len(lines) < len(cell_lines) else cell_lines
                lines = list(take) + lines
                owner: list[Cell | None] = [cell] * len(take)
                owners = owner + owners
            index -= 1
        end = len(lines) - offset if offset else len(lines)
        end = max(end, 0)
        start = max(end - height, 0)
        return lines[start:end], owners[start:end], total

