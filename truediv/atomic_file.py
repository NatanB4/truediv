"""Grava um arquivo inteiro ou nada: temporário na mesma pasta, `fsync` e troca de nome.

Disco cheio ou queda no meio deixava um arquivo pela metade com o nome do certo. O temporário que não chega a virar o
arquivo é apagado aqui mesmo (é deste processo); o arquivo que já existia fica como estava.
"""

from contextlib import suppress
import os
from pathlib import Path
import secrets
from time import sleep

_TRIES = 20  # nomes tentados se o sorteado já existe
_REPLACE_PAUSES = (0.02, 0.05, 0.1, 0.2) if os.name == "nt" else ()


def _temporary(folder: Path) -> tuple[int, Path]:
    """Arquivo novo na pasta. O `mkstemp` trata pasta sem permissão como nome repetido e, no Windows, tenta bilhões de
    nomes: aqui a falta de permissão sobe na primeira."""
    for _ in range(_TRIES):
        name = folder / f".{secrets.token_hex(8)}.tmp"
        try:
            return os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), name
        except FileExistsError:
            continue
    raise FileExistsError("nenhum nome livre para o arquivo temporário")


def write_atomic(path: Path, data: bytes) -> None:
    handle, name = _temporary(path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # No Windows um leitor com o destino aberto pode impedir a troca por um instante.
        for pause in _REPLACE_PAUSES:
            try:
                os.replace(name, path)
                return
            except PermissionError:
                sleep(pause)
        os.replace(name, path)
    except BaseException:
        with suppress(OSError):
            name.unlink()
        raise
