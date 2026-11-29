"""
O.R.I.O.N — Command Trust Ledger (v0.3.0 Sprint 4)

Cache persistente de assinaturas de comandos conhecidos e seguros.

Implementa a Autonomia Adaptativa: comandos que já foram aprovados
pelo usuário e executados com sucesso são registrados com uma assinatura
canônica. Em modo auto, o PEP consulta este ledger antes de pedir
confirmação ao usuário — se o comando é conhecido e seguro, executa
silenciosamente.

REGRAS DE SEGURANÇA (invioláveis):
───────────────────────────────────
  1. Comandos NUCLEAR_DESTRUCTIVE NUNCA são registrados no trust ledger.
     O NuclearSafetyGate sempre intercepta esses comandos, independente
     do histórico.
  2. Comandos só são registrados após execução BEM-SUCEDIDA (exit_code=0).
     Falhas não aprendem.
  3. O conteúdo do banco pode ser auditado e limpo pelo usuário a qualquer
     momento — é armazenado em ``~/.orion/command_trust.db``.
  4. Assinaturas são baseadas em padrão canônico (sem argumentos variáveis),
     não no comando literal. Ex: ``git commit -m *`` → ``git commit``.

Referências: ADR-017 (Command Trust Ledger & Autonomia Adaptativa).
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shlex
import sqlite3
import threading
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

def _default_db_path() -> Path:
    return Path.home() / ".orion" / "command_trust.db"
#: Validade de um ``allow`` do classificador em cache (assinatura canônica).
CLASSIFIER_CACHE_TTL_S = 7 * 24 * 3600.0


# ---------------------------------------------------------------------------
# Modelos de Dados
# ---------------------------------------------------------------------------


class CommandSignature(BaseModel):
    """Assinatura de um comando confiável registrado no ledger.

    Attributes:
        command_hash: SHA-256 do padrão canônico (8 hex chars).
        canonical_pattern: Padrão canônico do comando (sem args variáveis).
        first_executed_at: ISO-8601 UTC da primeira execução aprovada.
        last_executed_at: ISO-8601 UTC da última execução aprovada.
        execution_count: Número total de execuções bem-sucedidas registradas.
        last_exit_code: Código de saída da última execução (sempre 0 aqui).
        sudo_required: True se o comando requer sudo.
        trust_level: Nível de confiança: 'auto' (sem prompt) ou 'once' (sempre perguntar).
    """

    model_config = {"frozen": True}

    command_hash: str = Field(description="SHA-256 truncado do padrão canônico (8 chars)")
    canonical_pattern: str = Field(description="Padrão canônico do comando")
    first_executed_at: str = Field(description="ISO-8601 UTC da primeira execução")
    last_executed_at: str = Field(description="ISO-8601 UTC da última execução")
    execution_count: int = Field(ge=1, description="Total de execuções registradas")
    last_exit_code: int = Field(description="Código de saída da última execução")
    sudo_required: bool = Field(default=False, description="Requer sudo")
    trust_level: str = Field(default="auto", description="'auto' ou 'once'")


class TrustLookupResult(BaseModel):
    """Resultado de consulta ao CommandTrustLedger.

    Attributes:
        is_trusted: True se o comando é confiável e pode executar sem prompt.
        signature: A assinatura registrada (None se não encontrada).
        reason: Justificativa da decisão.
    """

    model_config = {"frozen": True}

    is_trusted: bool
    signature: CommandSignature | None
    reason: str


# ---------------------------------------------------------------------------
# Canonizador de Comandos
# ---------------------------------------------------------------------------


#: Interpretadores executam código arbitrário: nunca generalizam por prefixo (só o literal exato).
_INTERPRETERS = frozenset(
    {
        "python", "python3", "node", "bash", "sh", "zsh", "fish", "perl", "ruby", "php", "deno",
        "bun", "npx", "uvx", "pipx", "eval", "exec", "xargs", "env", "nohup", "timeout", "nice",
        "watch", "ssh", "docker", "podman", "kubectl", "make", "just", "source", ".",
    }
)
#: Programas que apagam, movem ou alteram permissões: nunca entram no ledger (ADR-046 decide).
_NEVER_TRUST = frozenset(
    {
        "rm", "rmdir", "mv", "dd", "truncate", "shred", "wipe", "chmod", "chown", "chgrp", "kill",
        "pkill", "killall", "mkfs", "fdisk", "parted", "sudo", "su", "doas", "pkexec", "crontab",
        "systemctl", "curl", "wget", "scp", "rsync", "tee", "ln", "find",
    }
)
#: Subcomandos do git que perdem trabalho ou reescrevem o remoto.
_GIT_DESTRUCTIVE = frozenset({"reset", "clean", "rebase", "filter-branch", "filter-repo", "gc", "prune", "reflog"})
_GIT_DESTRUCTIVE_FLAGS = frozenset(
    {"--force", "-f", "--force-with-lease", "--delete", "-d", "-D", "--hard", "--mirror", "--prune", "--all"}
)
#: Operadores do shell que encadeiam, redirecionam ou substituem comandos.
_SHELL_META = re.compile(r"[;&|<>\n]")
#: Substituição de comando roda até dentro de aspas duplas: vale no texto bruto.
_SUBSTITUTION = re.compile(r"`|\$\(")


def _outside_quotes(command: str) -> str:
    """Remove o conteúdo entre aspas (literais não executam operadores do shell)."""
    out: list[str] = []
    quote = ""
    for ch in command:
        if quote:
            if ch == quote:
                quote = ""
            continue
        if ch in "'\"":
            quote = ch
            continue
        out.append(ch)
    return "".join(out)


class CommandCanonicalizer:
    """Converte comandos literais em padrões canônicos para lookup no ledger.

    Remove argumentos variáveis (strings, paths, números) mantendo apenas
    a estrutura do comando. Isso permite que ``git commit -m "feat: xyz"``
    e ``git commit -m "fix: bug"`` tenham a mesma assinatura.

    Exemplos:
        ``git status``                     → ``git status``
        ``git commit -m "feat: add X"``   → ``git commit -m``
        ``npm test``                       → ``npm test``
        ``pytest tests/unit/test_foo.py`` → ``pytest``
        ``sudo apt install htop``          → ``sudo apt install``
        ``cat /tmp/file.txt``              → ``cat``
    """

    # Padrões que indicam argumentos variáveis (não fazem parte do padrão)
    _VARIABLE_PATTERNS = [
        re.compile(r'"[^"]*"'),           # Strings com aspas duplas
        re.compile(r"'[^']*'"),           # Strings com aspas simples
        re.compile(r"/[^\s]+"),           # Paths absolutos
        re.compile(r"\./[^\s]+"),         # Paths relativos com ./
        re.compile(r"\b\d+\b"),           # Números isolados
        re.compile(r"[^\s]+\.[a-z]{1,6}\b"),  # Arquivos com extensão
    ]

    @classmethod
    def canonicalize(cls, command: str) -> str:
        """Converte um comando literal em seu padrão canônico.

        Args:
            command: Comando literal a ser canonizado.

        Returns:
            Padrão canônico normalizado.
        """
        cmd = command.strip()
        if not cmd:
            return ""

        try:
            tokens = shlex.split(cmd)
        except ValueError:
            tokens = cmd.split()

        if not tokens:
            return ""

        canonical_tokens: list[str] = []
        i = 0
        n = len(tokens)

        # Tratar prefixo sudo
        if tokens[0].lower() == "sudo" and n > 1:
            canonical_tokens.append("sudo")
            i = 1

        if i >= n:
            return " ".join(canonical_tokens).lower()

        base_cmd = tokens[i].lower()
        canonical_tokens.append(base_cmd)
        i += 1

        # Ferramentas com subcomandos de pacotes (apt, brew, etc.)
        if base_cmd in {"apt", "apt-get", "yum", "dnf", "pacman", "brew"}:
            if i < n:
                canonical_tokens.append(tokens[i].lower())
            return " ".join(canonical_tokens).lower()

        # Ferramentas de sistema (systemctl, service)
        if base_cmd in {"systemctl", "service"}:
            if i < n:
                canonical_tokens.append(tokens[i].lower())
            return " ".join(canonical_tokens).lower()

        # Interpretadores: o literal inteiro é a assinatura (``python a.py`` ≠ ``python b.py``).
        if base_cmd in _INTERPRETERS:
            return " ".join([*canonical_tokens, *tokens[i:]]).strip()

        # Git: subcomando e TODAS as flags (``git push`` ≠ ``git push --force``); -m sem o valor.
        if base_cmd == "git":
            if i < n:
                sub = tokens[i].lower()
                canonical_tokens.append(sub)
                i += 1
                flags: set[str] = set()
                skip = False
                for token in tokens[i:]:
                    if skip:
                        skip = False
                        continue
                    if token in {"-m", "--message"}:
                        flags.add("-m")
                        skip = True
                    elif token.startswith("-"):
                        flags.add(token.split("=", 1)[0].lower())
                    elif token.startswith("+"):
                        flags.add("+refspec")  # push +main força como --force
                canonical_tokens.extend(sorted(flags))
            return " ".join(canonical_tokens).lower()

        # Gerenciadores de pacote JS (npm, yarn, pnpm)
        if base_cmd in {"npm", "yarn", "pnpm"}:
            if i < n:
                sub = tokens[i].lower()
                canonical_tokens.append(sub)
                i += 1
                if sub == "run" and i < n:
                    canonical_tokens.append(tokens[i].lower())
            return " ".join(canonical_tokens).lower()

        # Outros comandos/utilitários (pytest, cat, ls, etc.)
        while i < n:
            token = tokens[i]
            if (
                any(p.search(token) for p in cls._VARIABLE_PATTERNS)
                or "/" in token
                or "\\" in token
                or "." in token
                or token.isdigit()
            ):
                break
            if token.startswith("-"):
                canonical_tokens.append(token.lower())
                i += 1
            else:
                break

        return " ".join(canonical_tokens).lower().strip()

    @classmethod
    def is_trustable(cls, command: str) -> bool:
        """True se *command* pode ser aprendido/consultado no ledger (PEP, ADR-017/046).

        Nunca: comandos compostos (``;``, ``&&``, ``|``, redirecionamento, ``$(...)``), que
        herdariam a confiança do primeiro; programas que apagam/movem/elevam; git que perde
        trabalho ou força o remoto.
        """
        cmd = command.strip()
        if not cmd or _SUBSTITUTION.search(cmd) or _SHELL_META.search(_outside_quotes(cmd)):
            return False
        try:
            tokens = shlex.split(cmd)
        except ValueError:
            return False
        if not tokens:
            return False
        base = Path(tokens[0]).name.lower()
        if base in _NEVER_TRUST or "=" in tokens[0]:
            return False
        if base == "git":
            rest = [t.lower() for t in tokens[1:]]
            sub = next((t for t in rest if not t.startswith("-")), "")
            if sub in _GIT_DESTRUCTIVE:
                return False
            if any(t.split("=", 1)[0] in _GIT_DESTRUCTIVE_FLAGS or t.startswith("+") for t in rest):
                return False
            if sub == "checkout" and "--" in rest:
                return False
        return True

    @classmethod
    def compute_hash(cls, canonical: str) -> str:
        """Calcula o hash SHA-256 truncado do padrão canônico.

        Args:
            canonical: Padrão canônico do comando.

        Returns:
            8 primeiros caracteres hexadecimais do SHA-256.
        """
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8]


# ---------------------------------------------------------------------------
# Command Trust Ledger
# ---------------------------------------------------------------------------


class CommandTrustLedger:
    """Cache persistente SQLite de assinaturas de comandos confiáveis.

    Armazena comandos que já foram aprovados pelo usuário e executados
    com sucesso. Em modo auto, o PEP consulta este ledger para evitar
    prompts repetitivos em comandos rotineiros e seguros.

    IMPORTANTE: Este ledger NÃO registra:
      - Comandos classificados como NUCLEAR_DESTRUCTIVE (sempre exigem popup)
      - Comandos com exit_code != 0 (falhas não aprendem)
      - Comandos que destroem dados irreversivelmente

    Thread-safe via lock de threading para uso em contextos assíncronos.

    Exemplo de uso:
        >>> ledger = CommandTrustLedger()
        >>> result = ledger.lookup("git status")
        >>> result.is_trusted
        True  # se já foi executado com sucesso antes
        >>> ledger.record_success("git commit -m 'feat: add X'", exit_code=0)
        >>> ledger.lookup("git commit -m 'fix: bug'").is_trusted
        True  # mesma assinatura canônica
    """

    def __init__(self, db_path: Path | None = None) -> None:
        """Inicializa o ledger e cria o banco SQLite se necessário.

        Args:
            db_path: Caminho do banco SQLite. Padrão: ``~/.orion/command_trust.db``.
        """
        self._db_path = db_path or _default_db_path()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._initialize_db()

    # ── API Pública ───────────────────────────────────────────────────────────

    def lookup(self, command: str) -> TrustLookupResult:
        """Verifica se um comando é confiável (já aprovado e executado com sucesso).

        Args:
            command: Comando literal a verificar.

        Returns:
            ``TrustLookupResult`` indicando se o comando é confiável.
        """
        canonical = CommandCanonicalizer.canonicalize(command)
        cmd_hash = CommandCanonicalizer.compute_hash(canonical)

        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM command_trust WHERE command_hash = ?",
                (cmd_hash,),
            ).fetchone()

        if row is None:
            return TrustLookupResult(
                is_trusted=False,
                signature=None,
                reason=f"Comando desconhecido: padrão '{canonical}' não está no trust ledger.",
            )

        sig = CommandSignature(
            command_hash=row["command_hash"],
            canonical_pattern=row["canonical_pattern"],
            first_executed_at=row["first_executed_at"],
            last_executed_at=row["last_executed_at"],
            execution_count=row["execution_count"],
            last_exit_code=row["last_exit_code"],
            sudo_required=bool(row["sudo_required"]),
            trust_level=row["trust_level"],
        )

        if sig.trust_level == "once":
            return TrustLookupResult(
                is_trusted=False,
                signature=sig,
                reason=f"Comando '{canonical}' configurado como 'once': sempre requer confirmação.",
            )

        return TrustLookupResult(
            is_trusted=True,
            signature=sig,
            reason=(
                f"Comando confiável: '{canonical}' executado com sucesso "
                f"{sig.execution_count}x. Última execução: {sig.last_executed_at}."
            ),
        )

    def record_success(
        self,
        command: str,
        exit_code: int = 0,
        *,
        trust_level: str = "auto",
    ) -> CommandSignature:
        """Registra uma execução bem-sucedida de um comando.

        Cria ou atualiza a assinatura do comando no ledger.

        IMPORTANTE: Chame este método APENAS após confirmar que:
          1. O comando NÃO é NUCLEAR_DESTRUCTIVE.
          2. O exit_code indica sucesso.

        Args:
            command: Comando literal executado.
            exit_code: Código de saída (deve ser 0 para sucesso).
            trust_level: Nível de confiança: 'auto' (executar sem prompt)
                         ou 'once' (sempre perguntar).

        Returns:
            ``CommandSignature`` criada ou atualizada.
        """
        canonical = CommandCanonicalizer.canonicalize(command)
        cmd_hash = CommandCanonicalizer.compute_hash(canonical)
        now_iso = datetime.now(UTC).isoformat()
        sudo_required = command.strip().startswith("sudo ")

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT execution_count, first_executed_at FROM command_trust "
                "WHERE command_hash = ?",
                (cmd_hash,),
            ).fetchone()

            if existing:
                new_count = existing["execution_count"] + 1
                first_at = existing["first_executed_at"]
                conn.execute(
                    """
                    UPDATE command_trust
                    SET last_executed_at = ?,
                        execution_count  = ?,
                        last_exit_code   = ?,
                        trust_level      = ?
                    WHERE command_hash = ?
                    """,
                    (now_iso, new_count, exit_code, trust_level, cmd_hash),
                )
            else:
                new_count = 1
                first_at = now_iso
                conn.execute(
                    """
                    INSERT INTO command_trust
                        (command_hash, canonical_pattern, first_executed_at,
                         last_executed_at, execution_count, last_exit_code,
                         sudo_required, trust_level)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cmd_hash,
                        canonical,
                        first_at,
                        now_iso,
                        new_count,
                        exit_code,
                        int(sudo_required),
                        trust_level,
                    ),
                )

        logger.debug(
            "TrustLedger: comando registrado — padrão='%s', hash=%s, execuções=%d",
            canonical,
            cmd_hash,
            new_count,
        )

        return CommandSignature(
            command_hash=cmd_hash,
            canonical_pattern=canonical,
            first_executed_at=first_at,
            last_executed_at=now_iso,
            execution_count=new_count,
            last_exit_code=exit_code,
            sudo_required=sudo_required,
            trust_level=trust_level,
        )

    def revoke(self, command: str) -> bool:
        """Remove um comando do ledger de confiança.

        Args:
            command: Comando literal a revogar.

        Returns:
            True se o comando foi encontrado e removido; False se não existia.
        """
        canonical = CommandCanonicalizer.canonicalize(command)
        cmd_hash = CommandCanonicalizer.compute_hash(canonical)

        with self._connect() as conn:
            cursor = conn.execute(
                "DELETE FROM command_trust WHERE command_hash = ?",
                (cmd_hash,),
            )
            deleted = cursor.rowcount > 0

        if deleted:
            logger.info(
                "TrustLedger: confiança revogada — padrão='%s', hash=%s",
                canonical,
                cmd_hash,
            )
        return deleted

    def list_trusted(self) -> list[CommandSignature]:
        """Lista todos os comandos registrados no ledger.

        Returns:
            Lista de ``CommandSignature`` ordenada por data da última execução.
        """
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM command_trust ORDER BY last_executed_at DESC"
            ).fetchall()

        return [
            CommandSignature(
                command_hash=row["command_hash"],
                canonical_pattern=row["canonical_pattern"],
                first_executed_at=row["first_executed_at"],
                last_executed_at=row["last_executed_at"],
                execution_count=row["execution_count"],
                last_exit_code=row["last_exit_code"],
                sudo_required=bool(row["sudo_required"]),
                trust_level=row["trust_level"],
            )
            for row in rows
        ]

    def clear(self) -> int:
        """Remove todos os registros do ledger (útil para testes e reset).

        Returns:
            Número de registros removidos.
        """
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM command_trust")
            count = cursor.rowcount
        logger.warning("TrustLedger: %d registros removidos do ledger.", count)
        return count

    # ── Cache do classificador (ADR-046, v0.5.3 Sprint 2) ─────────────────────

    def classifier_lookup(self, signature: str, max_age_s: float = CLASSIFIER_CACHE_TTL_S) -> str | None:
        """Motivo do ``allow`` em cache para *signature*, se ainda válido."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT reason, created_at FROM classifier_cache WHERE signature = ?",
                (signature,),
            ).fetchone()
        if row is None:
            return None
        try:
            created = datetime.fromisoformat(row["created_at"])
        except ValueError:
            return None
        if (datetime.now(UTC) - created).total_seconds() > max_age_s:
            return None
        return str(row["reason"])

    def classifier_store(self, signature: str, reason: str) -> None:
        """Guarda um ``allow`` do estágio 2 (só ``allow``: negar depende do contexto do pedido)."""
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO classifier_cache (signature, reason, created_at) VALUES (?, ?, ?)",
                (signature, reason[:300], datetime.now(UTC).isoformat()),
            )

    def classifier_clear(self) -> int:
        with self._connect() as conn:
            return conn.execute("DELETE FROM classifier_cache").rowcount

    # ── Internals ─────────────────────────────────────────────────────────────

    def _initialize_db(self) -> None:
        """Cria o schema SQLite se ainda não existir."""
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS command_trust (
                    command_hash       TEXT PRIMARY KEY,
                    canonical_pattern  TEXT NOT NULL,
                    first_executed_at  TEXT NOT NULL,
                    last_executed_at   TEXT NOT NULL,
                    execution_count    INTEGER NOT NULL DEFAULT 1,
                    last_exit_code     INTEGER NOT NULL DEFAULT 0,
                    sudo_required      INTEGER NOT NULL DEFAULT 0,
                    trust_level        TEXT NOT NULL DEFAULT 'auto'
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_trust_last_exec "
                "ON command_trust (last_executed_at)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS classifier_cache ("
                "signature TEXT PRIMARY KEY, reason TEXT NOT NULL, created_at TEXT NOT NULL)"
            )

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection, None, None]:
        """Abre uma conexão SQLite thread-safe com row_factory configurada."""
        with self._lock:
            conn = sqlite3.connect(str(self._db_path))
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()


# ---------------------------------------------------------------------------
# Confiança que aprende (ADR-061, v0.5.4 Sprint 2)
# ---------------------------------------------------------------------------

#: Aprovações seguidas (sem recusa nem ``/undo``) até a oferta "sempre permitir".
TRUST_MIN_APPROVALS = 5
#: Dias distintos mínimos entre essas aprovações.
TRUST_MIN_DAYS = 2
#: Sem uso por esse tempo, a classe confiável decai e volta a perguntar.
TRUST_DECAY_DAYS = 60

TrustStatus = str  # "learning" | "offered" | "declined" | "trusted"

_NUMBER = re.compile(r"^[+-]?\d+(?:[.,]\d+)?[kKmMgG%]?$")


def _path_shape(token: str, *, home: Path, project: Path | None) -> str | None:
    """``<projeto>``, ``<home>`` ou ``<sistema>`` se *token* parece caminho; senão None."""
    if not token or not (token.startswith(("/", "~", "./", "../")) or "/" in token or token in (".", "..")):
        return None
    raw = token.replace("$HOME", str(home)).replace("${HOME}", str(home))
    try:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = (project or home) / path
        resolved = Path(os.path.normpath(path))
    except (OSError, ValueError):
        return "<sistema>"
    if project is not None and project != home and resolved.is_relative_to(project):
        return "<projeto>"
    if resolved.is_relative_to(home):
        return "<home>"
    return "<sistema>"


def class_signature(command: str, *, home: Path | None = None, project: Path | None = None) -> str | None:
    """Assinatura da classe de um comando (ADR-061): programa + subcomando + forma dos argumentos.

    Caminhos viram ``<projeto>``/``<home>``/``<sistema>``; números e nomes viram ``*``; flags ficam
    (``--x=valor`` vira ``--x=*``). Interpretadores mantêm o literal (cada script é uma classe).
    None quando o comando nunca pode ser aprendido (composto, destrutivo, ``sudo``...).
    """
    if not CommandCanonicalizer.is_trustable(command):
        return None
    try:
        tokens = shlex.split(command.strip())
    except ValueError:
        return None
    if not tokens:
        return None
    home = (home or Path.home()).resolve()
    project = project.resolve() if project is not None else None
    program = Path(tokens[0]).name.lower()
    if program in _INTERPRETERS:
        return " ".join([program, *tokens[1:]])
    rest = tokens[1:]
    sub = ""
    flags: list[str] = []
    shapes: list[str] = []
    for token in rest:
        if token.startswith("-") and len(token) > 1:
            flag = token.split("=", 1)[0].lower()
            flags.append(f"{flag}=*" if "=" in token else flag)
            continue
        shape = _path_shape(token, home=home, project=project)
        if shape is None and not sub and not shapes and re.fullmatch(r"[a-z][a-z0-9_-]*", token):
            sub = token.lower()
            continue
        if shape is None:
            shape = "#" if _NUMBER.match(token) else "*"
        if not shapes or shapes[-1] != shape:
            shapes.append(shape)
    parts = [program, *([sub] if sub else []), *sorted(set(flags)), *shapes]
    return " ".join(parts)


class TrustClass(BaseModel):
    """Placar de uma classe de comando (ADR-061)."""

    signature: str
    example: str = ""
    approvals: int = 0
    refusals: int = 0
    days: list[str] = Field(default_factory=list)
    status: TrustStatus = "learning"
    first_at: str = ""
    last_at: str = ""
    last_used_at: str = ""
    offered_at: str = ""
    promoted_at: str = ""
    note: str = ""

    @property
    def trusted(self) -> bool:
        return self.status == "trusted"

    @property
    def offer_due(self) -> bool:
        return (
            self.status == "learning"
            and self.approvals >= TRUST_MIN_APPROVALS
            and len(self.days) >= TRUST_MIN_DAYS
            and self.refusals == 0
        )

    def describe(self) -> str:
        if self.status == "trusted":
            return f"confiável desde {self.promoted_at[:10]}"
        if self.status == "offered":
            return f"oferta pendente ({self.approvals} aprovações em {len(self.days)} dias)"
        if self.status == "declined":
            return "oferta recusada"
        tail = f"; {self.note}" if self.note else ""
        return f"aprendendo: {self.approvals}/{TRUST_MIN_APPROVALS} aprovações, {len(self.days)}/{TRUST_MIN_DAYS} dias{tail}"


_TRUST_SCHEMA = """
CREATE TABLE IF NOT EXISTS trust_class (
    signature TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
"""


class ClassTrust:
    """Confiança por classe no mesmo ``command_trust.db`` (estado protegido do ORION).

    Só o Senhor promove (aceitando a oferta); o ORION nunca sobe a própria permissão. Uma
    recusa, um ``/undo`` ou uma falha com dano rebaixa e zera a sequência; 60 dias sem uso decaem.
    """

    def __init__(self, db_path: Path | None = None, *, clock: Any = None) -> None:
        self._db_path = db_path or _default_db_path()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._clock = clock or (lambda: datetime.now(UTC))
        with self._connect() as conn:
            conn.executescript(_TRUST_SCHEMA)

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection, None, None]:
        with self._lock:
            conn = sqlite3.connect(str(self._db_path))
            conn.execute("PRAGMA journal_mode=WAL")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def get(self, signature: str) -> TrustClass | None:
        with self._connect() as conn:
            row = conn.execute("SELECT data FROM trust_class WHERE signature = ?", (signature,)).fetchone()
        return TrustClass.model_validate_json(row[0]) if row else None

    def _put(self, tc: TrustClass) -> TrustClass:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO trust_class (signature, data) VALUES (?, ?)",
                (tc.signature, tc.model_dump_json()),
            )
        return tc

    def classes(self) -> list[TrustClass]:
        with self._connect() as conn:
            rows = conn.execute("SELECT data FROM trust_class").fetchall()
        order = {"trusted": 0, "offered": 1, "learning": 2, "declined": 3}
        items = [TrustClass.model_validate_json(r[0]) for r in rows]
        return sorted(items, key=lambda t: (order.get(t.status, 9), -t.approvals, t.signature))

    def record(self, signature: str, *, approved: bool, example: str = "") -> TrustClass:
        """Soma uma decisão do Senhor (TUI, Telegram, Inbox) no placar da classe."""
        now = self._clock()
        tc = self.get(signature) or TrustClass(signature=signature, first_at=now.isoformat())
        tc.example = (example or tc.example)[:300]
        tc.last_at = now.isoformat()
        if approved:
            tc.approvals += 1
            day = now.date().isoformat()
            if day not in tc.days:
                tc.days = [*tc.days, day][-30:]
            return self._put(tc)
        tc.refusals += 1
        return self._put(self._reset(tc, "recusa"))

    @staticmethod
    def _reset(tc: TrustClass, reason: str) -> TrustClass:
        tc.status = "learning"
        tc.approvals = 0
        tc.refusals = 0
        tc.days = []
        tc.promoted_at = ""
        tc.offered_at = ""
        tc.note = f"rebaixada: {reason}"
        return tc

    def mark_offered(self, signature: str) -> TrustClass | None:
        tc = self.get(signature)
        if tc is None:
            return None
        tc.status = "offered"
        tc.offered_at = self._clock().isoformat()
        return self._put(tc)

    def accept(self, signature: str) -> TrustClass | None:
        """Só o Senhor chama (oferta aceita ou ``/trust accept``)."""
        tc = self.get(signature)
        if tc is None:
            return None
        now = self._clock().isoformat()
        tc.status = "trusted"
        tc.promoted_at = now
        tc.last_used_at = now
        tc.note = ""
        return self._put(tc)

    def decline(self, signature: str) -> TrustClass | None:
        tc = self.get(signature)
        if tc is None:
            return None
        tc.status = "declined"
        return self._put(tc)

    def demote(self, signature: str, reason: str) -> bool:
        tc = self.get(signature)
        if tc is None:
            return False
        was = tc.status
        self._put(self._reset(tc, reason))
        return was in ("trusted", "offered") or tc.approvals > 0

    def revoke(self, signature: str) -> bool:
        with self._connect() as conn:
            return conn.execute("DELETE FROM trust_class WHERE signature = ?", (signature,)).rowcount > 0

    def is_trusted(self, signature: str) -> bool:
        """Confiável e usada nos últimos 60 dias (senão decai e volta a perguntar)."""
        tc = self.get(signature)
        if tc is None or tc.status != "trusted":
            return False
        try:
            last = datetime.fromisoformat(tc.last_used_at or tc.promoted_at)
        except ValueError:
            last = None
        if last is None or (self._clock() - last).days >= TRUST_DECAY_DAYS:
            self._put(self._reset(tc, f"{TRUST_DECAY_DAYS} dias sem uso"))
            return False
        return True

    def touch(self, signature: str) -> None:
        tc = self.get(signature)
        if tc is not None:
            tc.last_used_at = self._clock().isoformat()
            self._put(tc)

    def demote_command(self, command: str, reason: str, *, home: Path | None = None, project: Path | None = None) -> list[str]:
        """``/undo`` de uma ação: rebaixa a classe (com e sem o escopo do projeto)."""
        demoted: list[str] = []
        for proj in {project, None}:
            sig = class_signature(command, home=home, project=proj)
            if sig and sig not in demoted and self.demote(sig, reason):
                demoted.append(sig)
        return demoted
