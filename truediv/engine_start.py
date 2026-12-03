"""Partida e saída do motor: o que fazer quando algo não abre, e fechar tudo sem esconder o erro que parou o motor.

- Banco travado por outro programa, sem acesso ou cópia que não cabe no disco: o motor **espera** e tenta de novo, dizendo o
  motivo, em vez de sair com erro (o Electron desistia na quinta saída e mandava reinstalar). "Não consegui abrir"
  não é "corrompido": só o banco corrompido, ou de app mais novo, sai com o código próprio (`db_recovery`).
  O disco cheio dito pelo próprio banco (SQLITE_FULL) não espera: sobe. Somente leitura passa antes por `refuses`.
- A espera é antes de montar o motor: `open_store` **prova a escrita** numa conexão própria, que fecha sempre. Montar e
  desmontar o motor a cada tentativa deixava conexões com transação aberta (que travavam a tentativa seguinte, com o
  outro programa já fora), threads, modelos na memória e uma cópia do banco por tentativa. Motor que mesmo assim não
  termina de montar fecha o que abriu (`discard`), e a partida faz no máximo uma cópia `pre_migration`.
- Qualquer outro erro de partida deixa a pilha no `truediv.log` (QA do motor, M1) e sai como antes.
- Na saída, cada parte fecha no seu `try`: uma que falha não impede as outras (o banco fecha por último) nem troca a
  exceção que parou o motor.
"""

from collections.abc import Callable, Iterable
import gc
import logging
from pathlib import Path
import queue
import sqlite3
import time
from typing import TypeVar

from truediv import db_schema
from truediv.db_backup import BackupBusy, BackupError
from truediv.db_trouble import Trouble, classify, disk_full
from truediv.engine_guard import note, stack
from truediv.store import RunStore

_LOG = logging.getLogger(__name__)

PROVE_SECONDS = 0.25  # espera pela trava em cada prova de escrita
WAIT_SECONDS = 2.0  # entre uma tentativa de abrir e a outra
CHECK_SECONDS = 0.1  # o pedido de sair é atendido logo, mesmo esperando
WAITING = {
    Trouble.BUSY: "O banco do TrueDiv está em uso por outro programa. Feche esse programa. "
                  "O TrueDiv continua sozinho quando o banco for liberado.",
    Trouble.FULL: "Disco cheio: o TrueDiv não consegue abrir. Libere espaço no disco: ele abre sozinho em seguida.",
    Trouble.UNAVAILABLE: "O TrueDiv não conseguiu abrir o banco agora (permissão, disco ou sincronização da pasta). Pause o "
                         "OneDrive, o Dropbox ou o antivírus nessa pasta: ele abre sozinho em seguida.",
}
NOT_STARTED = ("Não foi possível iniciar a captura. Confira o Client.txt, o cache e a sessão do Windows. O detalhe ficou "
               "no truediv.log.")
Built = TypeVar("Built")


def waits(error: BaseException) -> Trouble | None:
    """O tipo do problema, se vale esperar por ele na partida (a cópia de antes de migrar vale pelo motivo dela)."""
    while isinstance(error, BackupError) and error.__cause__ is not None and classify(error) not in WAITING:
        error = error.__cause__
    kind = Trouble.BUSY if isinstance(error, BackupBusy) else classify(error)
    return kind if kind in WAITING else None


def prove_writable(path: Path) -> None:
    """Grava de verdade no banco (o número do esquema, o mesmo que já está lá), numa conexão própria: trava de escrita,
    de leitura, disco cheio e falta de permissão aparecem aqui, antes de o motor existir. Banco de app mais novo não é
    tocado: quem o recusa é o `RunStore`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=PROVE_SECONDS, isolation_level=None)
    try:
        if db_schema.version(db) > db_schema.SCHEMA_VERSION:
            return
        db.execute("BEGIN EXCLUSIVE")
        db.execute(f"PRAGMA user_version = {db_schema.version(db)}")
        db.execute("COMMIT")
    finally:
        db.close()  # desfaz o que não foi confirmado


class OneCopyStore(RunStore):
    """`RunStore` que faz no máximo uma cópia `pre_migration` por partida, por mais vezes que o banco precise ser aberto:
    a rotação guarda poucas, e uma por tentativa apagaria as de antes."""

    def __init__(self, path: Path, copies: list[Path]) -> None:
        self._copies = copies
        super().__init__(path)

    def backup(self, kind: str = "pre_migration") -> Path:
        if kind != "pre_migration":
            return super().backup(kind)
        if not any(copy.exists() for copy in self._copies):
            self._copies.append(super().backup(kind))
        return self._copies[-1]


def open_store(path: Path, copies: list[Path] | None = None) -> RunStore:
    """O banco, com a escrita provada antes. `copies`: as cópias já feitas nesta partida."""
    prove_writable(path)
    return OneCopyStore(path, [] if copies is None else copies)


def discard(engine, store: RunStore | None) -> None:
    """Motor que não terminou de montar: solta as threads e o banco. Nada levanta daqui."""
    steps = []
    if engine is not None:
        steps.append(("o leitor de únicos", engine._close_reader))
    if store is not None:
        steps.append(("o banco", lambda: close_store(store)))
    close_all(steps, _LOG.warning)


def open_when_possible(build: Callable[[], Built], emit: Callable[[dict], None], commands: queue.Queue,
                       sleep: Callable[[float], None] = time.sleep,
                       refuses: Callable[[BaseException], bool] = lambda error: False) -> Built | None:
    """`build()`, tentado de novo enquanto o problema é dos que passam. Os comandos que chegam ficam na fila, na ordem;
    `None` se o overlay pediu para sair enquanto isso. Outro erro sobe, e também o que `refuses` não deixa esperar."""
    told = None
    while True:
        try:
            return build()
        except Exception as error:  # noqa: BLE001 - só os que passam ficam aqui; o resto sobe
            kind = waits(error)
            full = kind is Trouble.FULL and isinstance(error, sqlite3.Error)
            if kind is None or full or refuses(error):
                raise
        gc.collect()  # um motor que chegou a ser montado tem referências em círculo: sai da memória já
        if kind is not told:
            told = kind
            emit({"type": "db_wait", "kind": kind.value, "message": WAITING[kind]})
            emit({"type": "log", "message": WAITING[kind]})
        waited = 0.0
        while waited < WAIT_SECONDS:
            if _asked_to_quit(commands):
                return None
            sleep(CHECK_SECONDS)
            waited += CHECK_SECONDS


def _asked_to_quit(commands: queue.Queue) -> bool:
    with commands.mutex:  # só olha: tirar da fila e devolver no fim punha os pedidos atrás dos que chegassem depois
        return any(isinstance(message, dict) and message.get("cmd") == "quit" for message in commands.queue)


def failed(db_path: Path, error: BaseException, emit: Callable[[dict], None]) -> None:
    """Erro que impediu a partida: a pilha no log e, na tela, o motivo certo quando é disco cheio."""
    note(db_path, f"O motor não subiu: {type(error).__name__}\n{stack(error)}")
    emit({"type": "log", "message": WAITING[Trouble.FULL] if disk_full(error) else NOT_STARTED})


def close_all(steps: Iterable[tuple[str, Callable[[], object]]], log: Callable[[str], None]) -> None:
    """Fecha cada parte no seu `try`. Nada levanta daqui: num `finally`, trocaria a exceção que parou o motor."""
    for name, step in steps:
        try:
            step()
        except Exception as error:  # noqa: BLE001 - registrado com a pilha; as outras partes fecham
            try:
                log(f"Ao fechar, {name} falhou: {type(error).__name__}\n{stack(error)}")
            except Exception:  # noqa: BLE001 - o log também está fechando
                pass


def close_store(store) -> None:
    """Fecha o banco sem deixar transação aberta: o que não foi confirmado é desfeito, como numa queda."""
    try:
        store.db.rollback()
    except sqlite3.Error:
        pass
    store.close()
