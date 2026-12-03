"""Pasta temporária do modo demo: uma por execução, apagada na saída, e a limpeza das que um demo morto deixou.

O Electron mata o demo ao fechar, e cada execução deixava quatro pastas no %TEMP%. Agora é uma pasta só, com um
arquivo travado pelo processo (`owner.lock`): a trava some quando ele morre, mesmo à força, e o demo seguinte apaga a
pasta. **Só se apaga com a prova de que o dono morreu**; nome e idade não provam nada, e na dúvida ela fica:

- o `owner.lock` é deste app e desta pasta (o conteúdo dele é a assinatura com o nome da pasta: uma cópia guardada com
  outro nome não serve) **e** a trava dele está livre;
- a pasta tem o nome exato que o demo dá, é mais velha que `GRACE_SECONDS` e tem **só** arquivos que o demo cria. Ligação
  ou junção não é seguida.

As pastas das versões antigas não têm a trava: não há como provar que o dono morreu, e elas ficam.
"""

from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

PREFIX = "truediv-demo-"
LOCK = "owner.lock"
DATABASE = "demo.db"
GRACE_SECONDS = 120.0  # pasta recém-criada pode ainda não ter a trava ou o banco
_NAME = re.compile(r"^truediv-demo-[a-z0-9_]{8}$")
# O que o demo grava: qualquer outra coisa na pasta quer dizer que ela não é (só) dele.
_OURS = re.compile(r"^(?:owner\.lock|demo\.db(?:-journal|-wal|-shm)?|backups|live|log|cells|"
                   r"truediv-\d{8}-\d{6}-\w+\.(?:db|partial)|truediv\.log(?:\.1)?|capture_log\.jsonl(?:\.1)?|"
                   r"\d{8}T\d{6}_\w+\.(?:png|json)|\d+_\d+_\d+\.png)$")


def _lock(stream) -> bool:
    """Trava exclusiva do processo no arquivo, sem esperar. False: outro processo a tem."""
    try:
        if sys.platform == "win32":
            import msvcrt

            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _linked(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _only_ours(folder: Path) -> bool:
    for path in folder.rglob("*"):
        if _linked(path) or not _OURS.match(path.name):
            return False
    return True


def _candidates(base: Path, now: float) -> list[Path]:
    found = []
    for path in base.glob(f"{PREFIX}*"):
        try:
            if (_NAME.match(path.name) and not _linked(path) and path.is_dir() and now - path.stat().st_mtime > GRACE_SECONDS
                    and _only_ours(path)):
                found.append(path)
        except OSError:
            continue  # sumiu ou não se lê: não é desta vez
    return found


def _signature(folder: Path) -> bytes:
    """O que o dono escreve no `owner.lock`, depois do byte que fica travado."""
    return f"1 TrueDiv demo: {folder.name}\n".encode()


def _abandoned(folder: Path) -> bool:
    """O `owner.lock` é desta pasta e a trava dele está livre: o dono morreu."""
    try:
        with (folder / LOCK).open("r+b") as stream:
            if not _lock(stream):
                return False
            stream.seek(0)
            return stream.read(200) == _signature(folder)
    except OSError:
        return False


def sweep(base: Path | None = None, now: float | None = None) -> int:
    """Apaga as pastas de demos que comprovadamente morreram. Devolve quantas. Nunca levanta."""
    base = base or Path(tempfile.gettempdir())
    removed = 0
    for folder in _candidates(base, time.time() if now is None else now):
        if _abandoned(folder):
            shutil.rmtree(folder, ignore_errors=True)  # arquivo preso fica para a próxima
            removed += not folder.exists()
    return removed


class DemoFolder:
    """A pasta desta execução, com a trava na mão até o `close`."""

    def __init__(self, base: Path | None = None) -> None:
        self.path = Path(tempfile.mkdtemp(prefix=PREFIX, dir=base))
        self._stream = (self.path / LOCK).open("w+b")
        self._stream.write(_signature(self.path))
        self._stream.flush()
        _lock(self._stream)

    def close(self) -> None:
        self._stream.close()  # solta a trava
        shutil.rmtree(self.path, ignore_errors=True)
