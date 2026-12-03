"""Leitura e escrita de imagem por caminho, iguais em qualquer pasta.

O `cv2.imread`/`cv2.imwrite` abre o arquivo pelo caminho em bytes: no Windows, pasta com acento, cirílico ou japonês no
caminho dava `None` (ou não gravava), e as artes de monetário, gema e único sumiam sem erro. Aqui quem abre o arquivo é
o Python, e o OpenCV só decodifica o conteúdo: os pixels são os mesmos (tests/test_image_file.py compara um a um). A
única diferença conhecida é o JPEG cortado, que o `imread` completava com cinza e aqui é `None`; o app só lê PNG.

Escrita: temporário na mesma pasta, `fsync` e troca de nome. Ícone pela metade ficava para sempre, porque quem baixa só
olha se o arquivo existe. O temporário tem nome próprio e é aberto em modo exclusivo: o `tempfile` do Python 3.12 no
Windows, numa pasta sem permissão de escrita, tenta 2^31 nomes antes de desistir. O que um motor morto deixou sai na
abertura seguinte (`sweep_partials`): só o que tem o nosso nome e mais de uma hora.
"""

from contextlib import suppress
import os
from pathlib import Path
import re
from secrets import token_hex
from time import sleep, time

import cv2
import numpy as np

_PARTIAL = re.compile(r"td-parcial-[0-9]+-[0-9a-f]{16}\.tmp")  # o nome que o write_atomic dá: nada além dele é apagado
_PARTIAL_AGE = 3600  # segundos: o de um motor que ainda está gravando nunca tem isso
_swept: set[str] = set()  # pastas já varridas neste processo
_REPLACE_PAUSES = (0.02, 0.05, 0.1, 0.2)  # no Windows a troca falha enquanto outra thread lê o destino


def read_image(path: Path | str, flags: int = cv2.IMREAD_COLOR) -> np.ndarray | None:
    """Como o `cv2.imread`: `None` se o caminho é inválido ou o arquivo não existe, não abre, está vazio ou não é
    imagem."""
    if path is None:  # o `imread(str(None))` de antes também não achava nada
        return None
    try:
        data = np.fromfile(path, np.uint8)
    except (OSError, ValueError):  # ValueError: NUL ou caractere que não vira caminho
        return None
    return cv2.imdecode(data, flags) if data.size else None


def _replace(source: Path, target: Path) -> None:
    for pause in _REPLACE_PAUSES:
        try:
            return os.replace(source, target)
        except PermissionError:
            sleep(pause)
    os.replace(source, target)


def sweep_partials(folder: Path) -> int:
    """Apaga da pasta os temporários do `write_atomic` que um motor morto deixou. Uma vez por pasta e por processo; nunca
    levanta, nunca entra em subpasta e nunca toca em arquivo de outro nome, novo ou que seja ligação."""
    key = os.path.abspath(folder)
    if key in _swept:
        return 0
    removed = 0
    with suppress(OSError, ValueError):  # ValueError: caminho com NUL
        with os.scandir(folder) as entries:
            found = [e for e in entries if _PARTIAL.fullmatch(e.name)]
        _swept.add(key)
        for entry in found:
            with suppress(OSError):
                if entry.is_file(follow_symlinks=False) and time() - entry.stat(follow_symlinks=False).st_mtime > _PARTIAL_AGE:
                    os.unlink(entry.path)
                    removed += 1
    return removed


def _create(partial: Path):
    return open(partial, "xb")  # exclusivo: nunca trunca nem reaproveita o arquivo de outro


def write_atomic(path: Path, data: bytes) -> None:
    """Grava num temporário ao lado e troca de nome: nunca deixa `path` pela metade. Erro de disco sai como `OSError`."""
    sweep_partials(path.parent)
    partial = path.with_name(f"td-parcial-{os.getpid()}-{token_hex(8)}.tmp")
    temporary = _create(partial)
    try:
        try:
            temporary.write(data)
            temporary.flush()
            os.fsync(temporary.fileno())
        finally:
            temporary.close()  # com o disco cheio o close também falha: o temporário sai mesmo assim
        _replace(partial, path)
    except BaseException:
        with suppress(OSError):  # o erro que sai é o da escrita
            partial.unlink()
        raise


def write_png(path: Path, image: np.ndarray) -> None:
    """PNG com os mesmos bytes do `cv2.imwrite`, gravado inteiro ou não gravado (`OSError`)."""
    ok, data = cv2.imencode(".png", image)
    if not ok:
        raise OSError(f"não foi possível codificar {path.name}")
    write_atomic(path, data.tobytes())
