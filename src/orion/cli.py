"""
O.R.I.O.N — CLI Entry Point
Command-line interface using Typer + Rich with The Hunter Crest ASCII banner.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING

import typer
from rich.console import Console
from rich.text import Text

from orion import __version__
from orion.config import OrionConfig
from orion.tui.banner import BannerRenderer
from orion.tui.console import get_console
from orion.tui.keybindings import create_key_bindings
from orion.tui.prompt import InteractivePrompt
from orion.tui.status_bar import SessionStatusBar
from orion.tui.stream_renderer import StreamRenderer

if TYPE_CHECKING:
    from orion.tui.session import AgentSession

# ---------------------------------------------------------------------------
# App & Console
# ---------------------------------------------------------------------------

app = typer.Typer(
    name="orion",
    help="O.R.I.O.N — Operational Reasoning & Intelligence Orchestration Network",
    add_completion=False,
    rich_markup_mode="rich",
    no_args_is_help=False,
    invoke_without_command=True,
)

console = get_console()
err_console = Console(stderr=True)

# ---------------------------------------------------------------------------
# Banner
# ---------------------------------------------------------------------------


def print_banner(status_bar: SessionStatusBar | None = None) -> int:
    """Render the full ORION boot banner to the terminal and return line count."""
    renderer = BannerRenderer(status_bar=status_bar)
    console.print()
    rendered = renderer.render(terminal_width=console.width)
    console.print(rendered)
    try:
        panel_lines = len(
            list(console.render_lines(rendered, console.options.update_width(console.width)))
        )
        return panel_lines + 2
    except Exception:
        return 16


def configure_logging(home: Path | None = None) -> Path | None:
    """Envia todos os logs para ``~/.orion/logs/orion-agent.log``.

    Sem handler, o ``lastResort`` do logging despeja WARNING+ no stderr e estraga a TUI.
    """
    try:
        logs = (home or Path.home() / ".orion") / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        path = logs / "orion-agent.log"
        handler: logging.Handler = logging.FileHandler(path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    except OSError:
        handler, path = logging.NullHandler(), None
    root = logging.getLogger()
    for old in [h for h in root.handlers if isinstance(h, logging.StreamHandler)
                and not isinstance(h, logging.FileHandler)]:
        root.removeHandler(old)
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    return path


def _clear_screen(prompt: InteractivePrompt) -> None:
    """Redesenha o banner sem perder a sessão."""
    console.clear()
    print_banner(prompt.status_bar)


def _ask_project_trust(session: AgentSession) -> None:
    """Pergunta se o Senhor confia no settings.json do projeto (primeira vez ou após mudança)."""
    loaded = session.settings
    if not loaded.project_needs_trust:
        return
    from orion.tui.modal import ask_user_choice, is_interactive

    console.print("! Este projeto traz .orion/settings.json que pede para:", style="pep_warn")
    for line in loaded.project_summary():
        console.print(f"  › {line}", style="text_dim")
    if not is_interactive():
        console.print("  Sem terminal interativo: ignorado até o Senhor confiar.", style="text_dim")
        return
    options = [
        {"label": "Confiar", "description": "Aplica hooks, allow e modo deste projeto."},
        {"label": "Não confiar", "description": "Ignora o que afrouxa ou executa; mantém deny/ask."},
    ]
    answer = asyncio.run(ask_user_choice(console, "Confiar neste projeto?", options))
    if answer and answer[0] == "Confiar":
        session.trust_project()


def create_session(status_bar: SessionStatusBar, daily: bool = False, new: bool = False) -> AgentSession:
    """Constrói a sessão do agente; importado aqui para manter o boot do CLI leve."""
    from orion.tui.session import AgentSession

    session = AgentSession(
        status_bar=status_bar,
        console=console,
        daily=True if daily else None,
        workspace_thread=True,
        new_thread=new,
    )
    _ask_project_trust(session)
    if os.environ.get("ORION_MCP", "1") != "0":
        session.start_mcp()
    return session


def _resume_session(session: AgentSession, continue_session: bool, ref: str) -> str:
    """Aplica ``--continue``/``--resume``; devolve a mensagem a exibir (vazia se nenhuma flag)."""
    if not (continue_session or ref):
        return session.session_notice  # TUI em ``~`` ou ``--daily``: a daily do dia
    from orion.sessions import SessionNotFoundError

    try:
        return session.resume(ref or None)
    except SessionNotFoundError as exc:
        return f"! {exc} Iniciando sessão nova."


def create_prompt(status_bar: SessionStatusBar, session: AgentSession) -> InteractivePrompt:
    """Cria o prompt com os atalhos ligados à sessão."""
    renderer = session.renderer
    assert isinstance(renderer, StreamRenderer), "a TUI local usa sempre o RichSink"
    bindings = create_key_bindings(
        on_cycle_mode=session.cycle_mode,
        on_cycle_effort=session.cycle_effort,
        on_toggle_fast=session.toggle_fast,
        on_expand_reasoning=renderer.expand_reasoning,
        on_expand_output=renderer.expand_output,
    )
    prompt = InteractivePrompt(
        status_bar=status_bar,
        custom_key_bindings=bindings,
        dynamic_commands=session.dynamic_slash_infos,
        mcp_resources=session.mcp_resource_choices,
    )
    prompt.renderer = renderer
    return prompt


def run_interactive_repl(prompt: InteractivePrompt, session: AgentSession) -> None:
    """Loop interativo principal do terminal orion-agent."""
    from orion.tui.commands import CommandContext, CommandRegistry
    registry = CommandRegistry.discover()
    registry.set_dynamic(session.dynamic_commands())
    context = CommandContext(
        session=session,
        console=console,
        clear_screen=lambda: _clear_screen(prompt),
    )
    last_ctrl_c: float = 0.0

    while True:
        try:
            # Término de tasks em segundo plano chega por evento, entre os turnos.
            for event in session.pop_notifications():
                console.print(Text(f"● {session.format_notification(event)}", style="text_dim"))
            user_input = prompt.prompt(raise_on_interrupt=True)
            if not user_input or not user_input.strip():
                continue

            cleaned = user_input.strip()

            if cleaned in ("/exit", "/quit", "exit", "quit", ":q"):
                console.print("[text_dim]● Até logo, Senhor. Sessão finalizada.[/text_dim]\n")
                break

            registry.set_dynamic(session.dynamic_commands())  # custom, plugins e prompts MCP
            is_command = cleaned.startswith("/") or registry.get(cleaned) is not None
            if is_command:
                result = asyncio.run(
                    prompt.run_turn(registry.dispatch(cleaned, context), session.session_id)
                )
                if result is not None and result.output_message:
                    style = "text_dim" if result.success else "diff_del"
                    console.print(Text(result.output_message, style=style))
            else:
                asyncio.run(
                    prompt.run_turn(session.run_turn(cleaned), session.session_id, typeahead=True)
                )
            console.print()

        except EOFError:
            console.print("[text_dim]● Sessão finalizada.[/text_dim]\n")
            break
        except KeyboardInterrupt:
            now = time.monotonic()
            if now - last_ctrl_c < 2.0:
                console.print("\n[text_dim]● Até logo, Senhor. Sessão finalizada.[/text_dim]\n")
                break
            last_ctrl_c = now
            console.print("\n[text_dim]Ctrl+C de novo para sair (ou /exit)[/text_dim]\n")


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


@app.callback(invoke_without_command=True)
def cli_root(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        help="Show ORION version and exit.",
        is_eager=True,
    ),
    continue_session: bool = typer.Option(
        False, "--continue", "-c", help="Retoma a sessão mais recente deste diretório."
    ),
    resume: str = typer.Option(
        "", "--resume", "-r", help="Retoma uma sessão pelo id (ou prefixo)."
    ),
    daily: bool = typer.Option(
        False, "--daily", help="Anexa à daily do dia mesmo dentro de um repositório."
    ),
    new: bool = typer.Option(
        False, "--new", help="Thread nova neste repositório (não retoma a das últimas horas)."
    ),
) -> None:
    """O.R.I.O.N — Operational Reasoning & Intelligence Orchestration Network.

    Personal Operating Intelligence platform with Action-Observation Event Stream,
    5 Native Primitive Tools, deterministic PEP governance and structured Artifacts.
    """
    if version:
        console.print(f"[bold cyan]ORION[/bold cyan] [dim]v{__version__}[/dim]")
        raise typer.Exit()

    if ctx.invoked_subcommand is None:
        configure_logging()
        status_bar = SessionStatusBar.from_environment()
        from orion.tui.screen.mode import choose

        if choose(_orion_home()).mode == "fullscreen":
            run_fullscreen(status_bar, continue_session, resume, daily=daily, new=new)
            return
        session = create_session(status_bar, daily=daily, new=new)
        resume_message = _resume_session(session, continue_session, resume)
        if console.is_terminal:
            console.clear()
        print_banner(status_bar)  # sem dock (v0.5.1): o prompt vem logo abaixo do banner
        session.show_history()  # a conversa inteira da sessão retomada ou da daily (CA-26)
        if resume_message:
            console.print(Text(resume_message, style="text_dim"))
        prompt = create_prompt(status_bar, session)
        session.fire_hook_sync("SessionStart", {"source": "resume" if continue_session or resume else "startup"})
        try:
            run_interactive_repl(prompt, session)
        finally:
            session.shutdown()


def run_fullscreen(
    status_bar: SessionStatusBar,
    continue_session: bool = False,
    ref: str = "",
    *,
    daily: bool = False,
    new: bool = False,
) -> None:
    """Abre o ORION em tela cheia (ADR-043); ao sair deixa o resumo no scrollback normal."""
    import sys

    from orion.tui.screen.app import ScreenApp, build_parts
    from orion.tui.screen.mode import mark_started, mark_starting
    from orion.tui.session import AgentSession

    parts = build_parts(status_bar)
    session = AgentSession(
        status_bar=status_bar,
        console=parts.console,
        sink=parts.renderer,
        daily=True if daily else None,
        workspace_thread=True,
        new_thread=new,
    )
    _ask_project_trust(session)
    if os.environ.get("ORION_MCP", "1") != "0":
        session.start_mcp()
    notice = _resume_session(session, continue_session, ref)
    screen = ScreenApp(session, parts, status_bar, home=session.home, notice=notice)
    session.fire_hook_sync("SessionStart", {"source": "resume" if continue_session or ref else "startup"})
    mark_starting(session.home)
    try:
        screen.run()
        mark_started(session.home)
    finally:
        session.shutdown()
    console.print(screen.summary())
    if screen.relaunch:
        argv0 = sys.argv[0]
        os.execv(argv0, [argv0, "--resume", session.session_id])


@app.command(name="info")
def cmd_info() -> None:
    """Display current ORION configuration and runtime status."""
    config = OrionConfig.default()

    print_banner()

    from rich.table import Table

    table = Table(
        title="[bold cyan]Configuração Atual[/bold cyan]",
        border_style="dim blue",
        show_header=True,
        header_style="bold cyan",
    )
    table.add_column("Parâmetro", style="dim white", no_wrap=True)
    table.add_column("Valor", style="bright_white")

    table.add_row("Versão", f"v{__version__}")
    table.add_row("Modo de Roteamento", config.routing_mode.value)
    table.add_row("Nível de Autonomia", config.autonomy_level.value)
    table.add_row("Max Turns (Budget)", str(config.max_turns))
    table.add_row("Global Home", str(config.paths.global_home))
    table.add_row("Local Home", str(config.paths.local_home))
    table.add_row("Provedores Configurados", str(len(config.providers)))

    # Telemetria de Hardware & Ambiente (v0.2.0)
    try:
        from orion.runtime.environment import EnvironmentMonitor

        monitor = EnvironmentMonitor()
        telemetry = monitor.snapshot()
        headroom_icon = (
            "[green]✔ Seguro (>= 1.5GB)[/green]"
            if telemetry.headroom_safe
            else "[red]! Bloqueado (< 1.5GB)[/red]"
        )
        table.add_row(
            "RAM Livre / Total", f"{telemetry.ram_free_gb:.2f} GB / {telemetry.ram_total_gb:.2f} GB"
        )
        table.add_row("Carga de CPU (1m)", f"{telemetry.cpu_load_percent:.1f}%")
        table.add_row("Servidor de Display", telemetry.display_mode)
        table.add_row("Headroom Guard", headroom_icon)
    except Exception:
        pass

    # Identidade & Persona (v0.2.0)
    try:
        from orion.core.identity import IdentityManager

        identity = IdentityManager().get_identity()
        table.add_row("Origem Imutável", identity.immutable_origin)
        table.add_row("Persona Ativa", f"[bold cyan]{identity.persona_name}[/bold cyan]")
    except Exception:
        pass

    # Habilidades Descobertas (v0.2.0)
    try:
        from orion.skills.loader import SkillsLoader

        skills = SkillsLoader().discover()
        table.add_row(
            "Agent Skills Disponíveis",
            f"{len(skills)} descobertas ({', '.join(sorted(skills.keys()))})",
        )
    except Exception:
        pass

    console.print(table)
    console.print()


# ---------------------------------------------------------------------------
# Daemon e attach (v0.5.0 Sprint 7, ADR-032/033)
# ---------------------------------------------------------------------------

daemon_app = typer.Typer(help="Daemon opt-in do ORION (systemd --user).", no_args_is_help=True)
app.add_typer(daemon_app, name="daemon")


def _orion_home() -> Path:
    return Path.home() / ".orion"


setup_app = typer.Typer(help="Ajustes que exigem o Senhor presente.", no_args_is_help=True)
app.add_typer(setup_app, name="setup")


@setup_app.command(name="sudo")
def cmd_setup_sudo(
    forget: bool = typer.Option(False, "--forget", help="Apaga a senha do chaveiro."),
    sudoers: bool = typer.Option(False, "--sudoers", help="Gera o rascunho de /etc/sudoers.d/orion."),
    apply: bool = typer.Option(False, "--apply", help="Com --sudoers: valida e instala o rascunho."),
) -> None:
    """Senha do sudo no chaveiro do SO (opt-in, ADR-048) ou lista NOPASSWD revisada."""
    from orion.governance import sudo_setup

    outcome = sudo_setup.run(_orion_home(), forget_it=forget, sudoers=sudoers, apply=apply)
    for line in outcome.lines:
        style = "status_ok" if line.startswith("✔") else "diff_del" if line.startswith("✖") else "text_dim"
        console.print(Text(line, style=style))
    raise typer.Exit(outcome.code)


def _daemon_action(action: str, *, boot: bool = False) -> None:
    from orion.daemon.control import DaemonControlError, DaemonController, format_status

    try:
        outcome = asyncio.run(DaemonController(_orion_home()).run(action, boot=boot))
    except (DaemonControlError, RuntimeError, OSError) as exc:
        err_console.print(f"✖ {exc}")
        raise typer.Exit(1) from exc
    if isinstance(outcome, dict):
        for line in format_status(outcome):
            console.print(line, highlight=False)
    else:
        console.print(f"✔ {outcome}", highlight=False)


@daemon_app.command("run")
def cmd_daemon_run(
    force: bool = typer.Option(False, "--force", help="Roda em primeiro plano mesmo sem opt-in."),
) -> None:
    """Executa o daemon em primeiro plano (o que a unit do systemd chama)."""
    from orion.daemon.app import run_daemon
    from orion.settings import load_settings

    home = _orion_home()
    effective = load_settings(home, None).effective
    if not (effective.daemon.enabled or force):
        err_console.print("✖ daemon desligado (opt-in). Use `orion-agent daemon start` ou /daemon enable.")
        raise typer.Exit(2)
    from orion.scheduler.store import SchedulerLocked

    configure_logging(home)
    try:
        asyncio.run(run_daemon(home, effective.daemon, effective.ui, hooks=effective.hooks))
    except SchedulerLocked as exc:
        err_console.print("✖ já existe um daemon do ORION em execução.")
        raise typer.Exit(1) from exc
    except (RuntimeError, OSError) as exc:
        err_console.print(f"✖ daemon não iniciou: {exc}")
        raise typer.Exit(1) from exc


@daemon_app.command("status")
def cmd_daemon_status() -> None:
    """Estado do daemon, do serviço e do autostart."""
    _daemon_action("status")


@daemon_app.command("start")
def cmd_daemon_start() -> None:
    """Liga agora (marca o opt-in), sem autostart."""
    _daemon_action("start")


@daemon_app.command("stop")
def cmd_daemon_stop() -> None:
    """Para o daemon."""
    _daemon_action("stop")


@daemon_app.command("restart")
def cmd_daemon_restart() -> None:
    """Reinicia o daemon."""
    _daemon_action("restart")


@daemon_app.command("install")
def cmd_daemon_install() -> None:
    """Grava a unit do systemd --user (não liga nada)."""
    _daemon_action("install")


@daemon_app.command("enable")
def cmd_daemon_enable(
    boot: bool = typer.Option(False, "--boot", help="Sobe no boot (liga loginctl linger explicitamente)."),
) -> None:
    """Sobe no login (ou no boot com --boot)."""
    _daemon_action("enable", boot=boot)


@daemon_app.command("disable")
def cmd_daemon_disable() -> None:
    """Desliga tudo: autostart, unit e linger do ORION. Preserva ~/.orion."""
    _daemon_action("disable")


@app.command(name="attach")
def cmd_attach() -> None:
    """Anexa este terminal ao daemon (Inbox, eventos e prompts). Sair não derruba o daemon."""
    from orion.tui.attach import run_attach

    raise typer.Exit(asyncio.run(run_attach(_orion_home(), console)))


@app.command(name="update")
def cmd_update(
    check: bool = typer.Option(False, "--check", help="Só verifica se há versão nova."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Aplica sem perguntar (obrigatório fora de TTY)."),
    rollback: bool = typer.Option(False, "--rollback", help="Volta à versão anterior instalada."),
) -> None:
    """Atualiza o ORION instalado em ~/.local/share/orion (ADR-044)."""
    raise typer.Exit(run_update(check=check, yes=yes, rollback=rollback))


def run_update(*, check: bool = False, yes: bool = False, rollback: bool = False) -> int:
    """Executa ``orion update``; devolve o código de saída."""
    from orion import install

    try:
        if rollback:
            version = install.rollback()
            console.print(Text(f"✔ voltou para {version}", style="status_ok"))
            return 0
        plan = install.check_update()
        if not plan.available:
            console.print(Text(f"● {plan.current} é a versão mais nova", style="text_dim"))
            return 0
        console.print(Text(f"● versão nova: {plan.latest} (instalada: {plan.current})", style="text_primary"))
        if check:
            return 0
        if not yes:
            if not console.is_terminal:
                console.print(Text("! sem terminal interativo: use --yes", style="pep_warn"))
                return 2
            answer = console.input(f"Atualizar para {plan.latest}? [s/N] ").strip().lower()
            if answer not in ("s", "sim", "y", "yes"):
                console.print(Text("✖ cancelado", style="text_dim"))
                return 1
        with console.status("instalando…"):
            version = install.apply_update(plan)
        console.print(Text(f"✔ O.R.I.O.N {version} instalado · orion update --rollback volta", style="status_ok"))
        return 0
    except install.InstallError as exc:
        console.print(Text(f"✖ {exc}", style="diff_del"))
        return 1


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------


def main() -> None:
    """CLI entrypoint for orion-agent executable."""
    app()


def run() -> None:
    """Programmatic entrypoint (used by tests and direct invocation)."""
    app()


if __name__ == "__main__":
    main()
