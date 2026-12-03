"""Erro inesperado no motor (F8 da auditoria de 28/11): registra o tipo e a pilha e o motor segue.

Antes, qualquer exceção fora das previstas num comando, numa volta do laço principal ou numa thread
derrubava o motor (ou matava a thread em silêncio). No reinício, a entrada do mapa em andamento ficava como
não lida, e com o disco cheio o motor caía em laço. Agora:
- `Guard.run` cerca um passo do motor (um comando, uma fase do laço). O erro vai para o truediv.log com o
  tipo e a pilha, e a tela recebe uma mensagem genérica pelo canal de sempre (`{"type": "error"}`), ou a de
  disco cheio. O mesmo erro no mesmo lugar (o laço roda a cada 50 ms) volta a ser registrado só depois de
  `REPEAT_SECONDS`, com a contagem do que repetiu. Nada é engolido sem deixar a pilha no log. O que o banco ou o
  disco têm (travado, cheio, sem acesso, ilegível) chega com o nome certo (`db_trouble.py`);
- `keep_running` faz o mesmo numa volta de laço de thread: o erro vai para o log (com a pilha) e a thread
  segue para a próxima volta, em vez de morrer e deixar o recurso parado para sempre;
- `route_logging` manda os avisos do `logging` dos módulos (feeds, threads) para o truediv.log pela fila do
  motor (as threads não escrevem no stdout do protocolo), e `install_thread_hook` registra a pilha de
  qualquer thread que morra mesmo assim.
"""

from collections.abc import Callable
from datetime import datetime
import logging
from pathlib import Path
import threading
import time
import traceback

from truediv.db_trouble import Trouble, classify, disk_full  # noqa: F401 - `disk_full` reexportado

_LOG = logging.getLogger(__name__)

GENERIC = "Algo deu errado no motor do TrueDiv. Ele continua rodando; o detalhe ficou no truediv.log."
COMMAND_FAILED = "Não foi possível concluir isso agora. O detalhe ficou no truediv.log."
DISK_FULL = "Disco cheio: o TrueDiv não consegue gravar o que leu. Libere espaço no disco para continuar."
DB_BUSY = ("O banco do TrueDiv está travado por outro programa. O que foi lido fica guardado e é gravado quando "
           "ele liberar; feche o programa que abriu o banco.")
COMMAND_BUSY = "Banco travado por outro programa; nada foi alterado, tente de novo."
DB_UNAVAILABLE = ("O TrueDiv não conseguiu usar o banco agora (permissão, disco ou sincronização da pasta). Pause o "
                  "OneDrive, o Dropbox ou o antivírus nessa pasta; o detalhe ficou no truediv.log.")
DB_CORRUPT = ("O banco do TrueDiv tem uma parte ilegível. Feche e abra o TrueDiv: se ele não abrir, a tela oferece a "
              "última cópia. Nada foi apagado.")
SHARED = (DISK_FULL, DB_BUSY, DB_UNAVAILABLE, DB_CORRUPT)  # o mesmo problema visto de vários lugares
REPEAT_SECONDS = 60.0


def stack(error: BaseException) -> str:
    return "".join(traceback.format_exception(error)).rstrip()


def note(db_path: Path, text: str) -> None:
    """Acrescenta uma linha ao log local quando não há motor para gravá-la."""
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with (db_path.parent / "truediv.log").open("a", encoding="utf-8") as stream:
            stream.write(f"{datetime.now().astimezone():%Y-%m-%d %H:%M:%S%z} {text}\n")
    except OSError:
        return  # a falha no log não deve esconder a exceção do comando


def message_for(error: BaseException, message: str, *, command: bool = False) -> str:
    """O motivo que a tela mostra: disco cheio, banco travado, sem acesso ou ilegível; senão `message`. Num
    comando do jogador (`command`), o banco travado é recusado antes de mexer em nada (`engine_commands`)."""
    kind = classify(error)
    if kind is Trouble.FULL or disk_full(error):
        return DISK_FULL
    if kind is Trouble.BUSY:
        return COMMAND_BUSY if command else DB_BUSY
    if kind is Trouble.CORRUPT:
        return DB_CORRUPT
    return DB_UNAVAILABLE if kind is Trouble.UNAVAILABLE and not command else message


class Guard:
    """Um por motor. `log` grava no truediv.log; `notify` manda a mensagem para a tela."""

    def __init__(self, log: Callable[[str], None], notify: Callable[[str], None],
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._log, self._notify, self._clock = log, notify, clock
        self._seen: dict[tuple[str, str], tuple[float, int]] = {}  # (onde, tipo) -> (próximo registro, repetidas)
        self._told: dict[str, float] = {}  # aviso do banco -> até quando não se repete
        self.telling = False  # aviso do banco saindo agora: não é a resposta do comando em atendimento

    def report(self, where: str, error: BaseException, message: str = GENERIC, *, every: bool = False,
               command: bool = False) -> None:
        """`every`: registra e avisa toda vez (comando do jogador sempre tem resposta); sem ele, o mesmo erro
        no mesmo lugar só volta depois de `REPEAT_SECONDS` (fases do laço de 50 ms)."""
        key, now = (where, type(error).__name__), self._clock()
        due, repeats = self._seen.get(key, (0.0, 0))
        if now < due and not every:
            self._seen[key] = (due, repeats + 1)
            return
        self._seen[key] = (now + REPEAT_SECONDS, 0)
        again = f" (repetiu {repeats}x desde o último registro)" if repeats else ""
        self._log(f"Erro inesperado em {where}: {type(error).__name__}{again}\n{stack(error)}")
        text = message_for(error, message, command=command)
        if every or text not in SHARED:
            self._notify(text)
        else:
            self.tell(text)

    def tell(self, text: str) -> None:
        """Aviso do banco ou do disco, no máximo um a cada `REPEAT_SECONDS`: a mesma trava é achada em vários
        lugares (a tela, a leitura, o mapa, o custo), e para o jogador é um problema só."""
        now = self._clock()
        if now >= self._told.get(text, 0.0):
            self._told[text] = now + REPEAT_SECONDS
            self.telling = True
            try:
                self._notify(text)
            finally:
                self.telling = False

    def settled(self) -> None:
        """O problema do banco passou: o próximo avisa na hora."""
        self._told.clear()

    def run(self, where: str, step: Callable, *args, message: str = GENERIC, default=None, every: bool = False,
            command: bool = False):
        """`step(*args)`; erro inesperado vai para `report` e devolve `default`."""
        try:
            return step(*args)
        except Exception as error:  # noqa: BLE001 - registrado com o tipo e a pilha (F8): o motor segue
            self.report(where, error, message, every=every, command=command)
            return default


def keep_running(step: Callable[[], object], name: str) -> None:
    """Uma volta do laço de uma thread: erro inesperado vai para o log com a pilha e o laço segue."""
    try:
        step()
    except Exception:  # noqa: BLE001 - a pilha vai para o log (logging.exception); a thread não morre
        _LOG.exception("%s: erro inesperado; tenta de novo na próxima volta.", name)


class _QueueHandler(logging.Handler):
    """Avisos do `logging` → texto (com a pilha, se houver) na fila que o laço do motor grava no log."""

    sink: Callable[[str], None] | None = None

    def emit(self, record: logging.LogRecord) -> None:
        sink = self.sink
        if sink is None:
            return
        try:
            sink(self.format(record))
        except Exception:  # noqa: BLE001 - o próprio log falhou: segue o padrão do logging
            self.handleError(record)


_HANDLER = _QueueHandler(logging.WARNING)
_HANDLER.setFormatter(logging.Formatter("%(name)s: %(message)s"))


def route_logging(sink: Callable[[str], None]) -> None:
    """Avisos (WARNING para cima) dos módulos `truediv.*` vão para `sink`. Chamar de novo só troca o destino."""
    _HANDLER.sink = sink
    logger = logging.getLogger("truediv")
    if _HANDLER not in logger.handlers:
        logger.addHandler(_HANDLER)


def install_thread_hook() -> None:
    """Thread que morre por erro não previsto: a pilha vai para o log do motor, além do stderr de sempre."""
    if getattr(threading.excepthook, "_truediv", False):
        return
    previous = threading.excepthook

    def hook(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is not SystemExit:
            name = args.thread.name if args.thread else "?"
            _LOG.critical("Thread %s parou por erro inesperado.", name,
                          exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        previous(args)

    hook._truediv = True  # type: ignore[attr-defined]
    threading.excepthook = hook
