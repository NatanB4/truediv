"""Primeira abertura no desenvolvimento: completa o que falta em `data/` com a semente versionada (`seed/`).

Vale só para o motor rodado do repositório (`npm start`, `python -m truediv.engine`) com o `data/` dele. No app
instalado, quem copia é o `tools/packaging/engine_entry.py`, com outras regras. Aqui a regra é uma só: cria o arquivo
que falta e nunca sobrescreve nem apaga o que existe, mesmo diferente da semente (`seed_sync.fill_missing`). Uma
falha não impede o motor de subir: vira aviso e log.
"""

from pathlib import Path
import sys
import traceback
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
_FAILED = "Não foi possível preparar todos os modelos e catálogos: alguns itens podem não ser reconhecidos."

Messages = list[tuple[str, bool]]  # (texto, mostrar ao jogador), para o log do motor
packaged: Messages = []  # app instalado: o que o engine_entry tem a dizer da cópia da semente


def complete(cache: Path, announce: Callable[[str], None]) -> Messages:
    """Completa `data/` se `cache` for o `data/cache` do repositório. Nunca levanta. `announce`: avisa antes de
    copiar, porque a primeira abertura leva alguns segundos."""
    if getattr(sys, "frozen", False):
        return list(packaged)  # quem copiou foi o engine_entry, antes de o motor subir
    try:
        messages = _complete(cache, announce)
    except Exception as error:  # noqa: BLE001 - a semente nunca impede o motor de subir
        stack = "".join(traceback.format_exception(type(error), error, error.__traceback__)).rstrip()
        messages = [(f"Semente: {type(error).__name__}\n{stack}", False), (_FAILED, True)]
    if any(show for _, show in messages):
        for text, _ in messages:
            print(text, file=sys.stderr)  # no desenvolvimento, o Electron mostra o stderr no console
    return messages


def _complete(cache: Path, announce: Callable[[str], None]) -> Messages:
    data = ROOT / "data"
    if cache.resolve() != (data / "cache").resolve():
        return []  # outra pasta de dados (teste, staging)
    if data.resolve() != ROOT.resolve() / "data":
        return [("Semente: data/ é uma ligação para outra pasta; nada copiado.", False)]
    packaging = str(ROOT / "tools" / "packaging")
    if packaging not in sys.path:
        sys.path.append(packaging)
    import seed_sync  # só aqui: o servidor de preços leva truediv/ sem tools/

    manifest = seed_sync.load_manifest(ROOT / "seed" / seed_sync.MANIFEST_NAME)
    if manifest is None:
        return [("Semente: seed/manifest.json ausente ou ilegível.", False), (_FAILED, True)]
    report = seed_sync.fill_missing(
        ROOT / "seed" / "data", manifest, data,
        lambda count: announce(f"Preparando {count} arquivos do catálogo e dos modelos (só na primeira abertura)."))
    messages: Messages = []
    if report.copied:
        messages.append((f"Semente: {len(report.copied)} arquivos copiados para data/.", False))
    if report.skipped:
        messages.append((f"Semente: {len(report.skipped)} arquivos não copiados (pasta ligada por junção ou par de "
                         f"outra versão): {', '.join(report.skipped[:3])}", False))
    if report.errors:
        messages += [(f"Semente: {len(report.errors)} falhas: {'; '.join(report.errors[:3])}", False), (_FAILED, True)]
    return messages
