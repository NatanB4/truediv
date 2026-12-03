"""Entrada do motor empacotado (PyInstaller).

    truediv-engine.exe engine <Client.txt> --json   motor (protocolo JSON por linha com o Electron)
    truediv-engine.exe demo                         motor com dados simulados
    truediv-engine.exe repair                       "Reparar dados" (com o TrueDiv fechado): confere a semente pelo hash
    truediv-engine.exe db-status                    estado do banco e cópias restauráveis (F6)
    truediv-engine.exe restore [NOME]               restaura a cópia mais nova restaurável (ou a do nome)
    truediv-engine.exe new-db                       guarda o banco atual e começa um novo na próxima abertura

O Electron empacotado sobe este executável com a pasta de dados do usuário (%APPDATA%\\TrueDiv) como pasta
atual, então os caminhos relativos do motor (`data/cache`, `data/truediv.db`, `data/models`...) ficam lá, nunca
na pasta do programa. Antes de subir, sincroniza a semente do pacote (catálogo, ícones e modelos) com `data/`
(`seed_sync.py`: cópia atômica, manifesto com sha256 e carimbo do que já foi copiado). Nenhum banco é copiado.
"""

import json
from pathlib import Path
import shutil
import sys

import seed_sync

if not getattr(sys, "frozen", False):  # rodado do repositório (testes): o pacote já leva o truediv
    sys.path.append(str(Path(__file__).resolve().parents[2]))
from truediv import engine_lock  # noqa: E402

BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
SEED = BUNDLE / "seed" / "data"
MANIFEST = BUNDLE / "seed" / seed_sync.MANIFEST_NAME
DATA = Path("data")
USAGE = "uso: truediv-engine.exe engine <Client.txt> --json | demo | repair | db-status | restore [NOME] | new-db"
# Modos do banco que não abre (truediv/db_recovery.py): rodam na pasta de dados, com o TrueDiv fechado.
DB_MODES = {"db-status": ["status"], "restore": ["restore"], "new-db": ["new"]}
ANNOUNCE_MIN = 20  # menos que isto copia num instante
FREE_MIN = 2 * 1024 * 1024  # menos que isto livre: a cópia falhou por falta de espaço
FIRST_TIME = "Preparando os dados pela primeira vez ({} arquivos). Pode levar um minuto; o TrueDiv abre sozinho em seguida."
UPDATING = "Atualizando os dados do TrueDiv ({} arquivos). Pode levar um minuto; ele abre sozinho em seguida."
SEED_FULL = "Disco cheio: os dados do TrueDiv não foram preparados por inteiro. Libere espaço no disco e abra de novo."
SEED_FAILED = "{} arquivos do TrueDiv não foram preparados: alguns itens podem não ser reconhecidos. Abra de novo."


def sync_user_data(repair: bool = False) -> seed_sync.SyncReport | None:
    """Semente do pacote para `data/`. Sem manifesto (pacote incompleto), não copia nada e avisa no stderr."""
    manifest = seed_sync.load_manifest(MANIFEST)
    if manifest is None:
        print("semente: manifesto ausente ou ilegível no pacote; nada copiado", file=sys.stderr)
        return None
    report = seed_sync.sync_seed(SEED, manifest, DATA, repair=repair)
    # Só no stderr (vai para logs\engine.log) quando algo mudou: abertura normal não escreve nada.
    if report.copied or report.kept or report.swept or report.bad_bundle or report.errors:
        print(f"semente: {json.dumps(report.summary(), ensure_ascii=False)}", file=sys.stderr)
    return report


def announce(manifest: dict | None, target: Path) -> int:
    """Antes da cópia: quantos arquivos faltam ou mudaram. Muitos deixam a abertura parada por até um minuto, e o
    overlay é avisado (D12): `preparing` para a tela, e `log`, que qualquer tela já mostra. Só olha nomes e o carimbo."""
    if manifest is None:
        return 0
    stamps = seed_sync._load_state(target / seed_sync.STATE_NAME)["files"]
    try:
        missing = set(seed_sync.missing_entries(manifest, target))
    except OSError:  # pasta que não se lista: a cópia diz o que falhou
        return 0
    changed = {rel for rel, entry in manifest["files"].items() if rel not in missing and isinstance(stamps.get(rel), dict)
               and stamps[rel].get("owner") != "engine" and isinstance(entry, dict)
               and stamps[rel].get("sha256") != entry.get("sha256")}
    count, first = len(missing) + len(changed), not stamps
    if count < ANNOUNCE_MIN:
        return 0
    text = FIRST_TIME if first else UPDATING
    _say({"type": "preparing", "done": False, "first": first, "files": count, "message": text.format(count)})
    _say({"type": "log", "message": text.format(count)})
    return count


def _say(message: dict) -> None:
    print(json.dumps(message, ensure_ascii=False), flush=True)


def _prepare() -> str | None:
    """Semente antes de subir o motor. Com outro motor aberto, não mexe nos arquivos que ele está lendo: o `main` do
    motor diz que já há um e sai. Devolve o que o jogador precisa saber, se algo não copiou."""
    lock = engine_lock.hold()
    if lock is None:
        return None
    try:
        count = announce(seed_sync.load_manifest(MANIFEST), DATA)
        report = sync_user_data()
    finally:
        lock.release()
    failed = len(report.errors) if report else 0
    if count:
        _say({"type": "preparing", "done": True, "files": count, "failed": failed})
    if not failed:
        return None
    full = shutil.disk_usage(DATA if DATA.exists() else Path()).free < FREE_MIN
    return SEED_FULL if full else SEED_FAILED.format(failed)


def _reconfigure_streams() -> None:
    # O executável congelado ignora `-u` e PYTHONIOENCODING: o protocolo é JSON por linha em UTF-8.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", line_buffering=True)
    sys.stdin.reconfigure(encoding="utf-8")


def main() -> int:
    _reconfigure_streams()
    mode, sys.argv = (sys.argv[1] if len(sys.argv) > 1 else ""), [sys.argv[0], *sys.argv[2:]]
    if mode in ("repair", "--repair"):
        lock = engine_lock.hold()
        if lock is None:  # o motor está lendo os mesmos arquivos
            _say({"type": "seed_repair", "ok": False, "message": "Feche o TrueDiv antes (o motor está aberto)."})
            return 2
        try:
            report = sync_user_data(repair=True)
        finally:
            lock.release()
        summary = report.summary() if report else {"error": "manifesto ausente"}
        print(json.dumps({"type": "seed_repair", **summary}, ensure_ascii=False))
        return 0 if report and not report.bad_bundle and not report.errors else 1
    if mode in DB_MODES:
        from truediv import db_recovery

        return db_recovery.main([*DB_MODES[mode], *sys.argv[1:]])
    if mode not in ("engine", "demo"):
        print(USAGE, file=sys.stderr)
        return 2
    trouble = _prepare()
    from truediv import dev_seed

    dev_seed.packaged = [(trouble, True)] if trouble else []  # o motor diz depois das mensagens da partida
    if mode == "demo":
        from truediv import demo

        return demo.main()
    from truediv import engine

    return engine.main()


if __name__ == "__main__":
    raise SystemExit(main())
