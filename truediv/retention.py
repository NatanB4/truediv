"""Retenção e exclusão dos dados locais de diagnóstico (L12).

- Excluir uma sessão apaga também as leituras do inventário, as células não lidas (com o
  recorte em `data/unknown_cells/`), os avisos da sessão e as capturas da volta (PNG/JSON) dos mapas dela.
- A retenção das capturas da volta pode ser indefinida (padrão), por 7, 14 ou 30 dias.
- A proteção de capturas vem ligada. Com ela ativa, a retenção e a exclusão de sessão preservam
  as imagens. O jogador ainda pode usar "Apagar capturas agora" com confirmação.
- Nada que apaga capturas roda sem confirmação: o motor devolve antes `capture_preview` (quantas
  capturas, de quantos mapas e sessões, e de quando) e só apaga com `confirm: true` e a marca (`mark`) dessa
  prévia. Se um arquivo ou uma linha apareceu ou sumiu no meio, nada sai e a prévia nova volta.

Só arquivos com o nome no padrão do app (`20261124T133058_416958Z_<seed>.png|json`) são tocados.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
from pathlib import Path
import re
import sqlite3

from truediv.messages import MessageText, message_text
from truediv.db_schema import ACTIVE_SETTING
from truediv.run_check import aware

RETENTION_SETTING = "capture_retention_days"
RETENTION_CHOICES = (0, 7, 14, 30)  # 0 = guardar tudo
PROTECT_SETTING = "capture_protect"  # "0" desliga; ausente ou qualquer outro valor: ligada
CAPTURE_NAME = re.compile(r"^(\d{8}T\d{6})_(\d{6})Z_(-?\d+)\.(png|json)$")
CAPTURE_SLACK = timedelta(minutes=10)  # a captura da volta sai depois do fim do mapa


@dataclass(frozen=True)
class CaptureFile:
    path: Path
    at: datetime
    seed: int


def capture_files(folder: Path) -> list[CaptureFile]:
    files = []
    try:
        entries = list(folder.iterdir())
    except OSError:
        return files
    for path in entries:
        match = CAPTURE_NAME.match(path.name)
        if not match or not path.is_file():
            continue
        at = datetime.strptime(f"{match[1]}{match[2]}", "%Y%m%dT%H%M%S%f").replace(tzinfo=UTC)
        files.append(CaptureFile(path, at, int(match[3])))
    return files


def is_protected(saved: str | None) -> bool:
    """Proteção da prova cega: ligada a menos que o jogador tenha desligado ("0")."""
    return saved != "0"


def retention_days(saved: str | None) -> int:
    """Dias da retenção gravada; ausente, ilegível ou fora da lista: 0 (guardar tudo), nunca erro ("²" passa no
    `isdigit` e quebra o `int`)."""
    return {str(days): days for days in RETENTION_CHOICES}.get(saved, 0)


def capture_keys(db: sqlite3.Connection) -> dict[str, str]:
    """As chaves das capturas gravadas no banco (sem a tabela `settings`: nenhuma, o padrão que não apaga nada)."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'settings'").fetchone():
        return {}
    return dict(db.execute("SELECT key, value FROM settings WHERE key IN (?, ?)", (PROTECT_SETTING, RETENTION_SETTING)))


def keep_after_restore(restored: sqlite3.Connection, current: dict[str, str] | None) -> None:
    """A pasta das capturas não volta com a cópia: a abertura seguinte só pode apagar o que apagaria com as chaves do
    banco atual (`current`; None = desconhecido) e também com as da cópia. Proteção se um dos dois protege (ou se o
    atual não se lê); retenção 0 se um dos dois guarda tudo, senão o prazo maior. Grava em `restored`, sem commit."""
    copy = capture_keys(restored)
    unknown = current is None
    current = current or {}
    changes = {}
    if not is_protected(copy.get(PROTECT_SETTING)) and (unknown or is_protected(current.get(PROTECT_SETTING))):
        changes[PROTECT_SETTING] = "1"
    days, mine = retention_days(copy.get(RETENTION_SETTING)), retention_days(current.get(RETENTION_SETTING))
    if days and (unknown or not mine or mine > days):
        changes[RETENTION_SETTING] = "0" if unknown or not mine else str(mine)
    if changes:  # a cópia sem as chaves (ou sem a tabela) já não apaga nada
        restored.executemany("INSERT INTO settings VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                             changes.items())


def _remove(paths) -> int:
    removed = 0
    for path in paths:
        try:
            Path(path).unlink()
            removed += 1
        except OSError:
            continue
    return removed


def _owner_runs(db: sqlite3.Connection, files: list[CaptureFile]) -> dict[Path, tuple[str, int]]:
    """Cada captura pertence a uma run só: a última run com o mesmo seed (de qualquer sessão) que
    começou antes dela, desde que a captura caia até o fim da run + a folga. Assim uma sessão nova
    no mesmo mapa (mesmo seed) não leva a captura da run seguinte."""
    owners: dict[Path, tuple[str, int]] = {}
    by_seed: dict[int, list[tuple[datetime, datetime, str]]] = {}
    for seed in {f.seed for f in files}:
        rows = db.execute("SELECT started_at, ended_at FROM runs WHERE seed = ?", (seed,)).fetchall()
        spans = []
        for started_at, ended_at in rows:
            try:
                start = aware(started_at).astimezone(UTC)
                end = aware(ended_at).astimezone(UTC) if ended_at else datetime.now(UTC)
            except (ValueError, TypeError, OverflowError, OSError):
                spans = []  # não se sabe de quem é cada captura deste seed: nenhuma sai, e as sessões continuam podendo sair
                break
            spans.append((start, end, started_at))
        by_seed[seed] = sorted(spans)
    for f in files:
        before = [span for span in by_seed.get(f.seed, []) if span[0] <= f.at]
        if before and f.at <= before[-1][1] + CAPTURE_SLACK:
            owners[f.path] = (before[-1][2], f.seed)
    return owners


@dataclass(frozen=True)
class SessionTargets:
    """O que sai com a sessão. A contagem da confirmação, a marca dela e a exclusão usam esta mesma lista."""
    runs: list
    cells: list
    reads: list
    picks: list
    notices: list
    images: list[Path]
    captures: list[Path]
    counts: dict
    mark: str


UNCHECKED = object()  # sem conferir a marca: só para quem chama direto, nunca para um pedido da tela


def _mark(*parts) -> str:
    """Marca curta do que a confirmação mostrou: muda quando muda qualquer coisa que sairia."""
    return hashlib.sha256(repr(parts).encode("utf-8", "backslashreplace")).hexdigest()[:32]


def _inside(folder: Path, image) -> bool:
    try:
        return Path(image).resolve().parent == folder
    except (OSError, ValueError, TypeError):
        return False


def session_targets(db: sqlite3.Connection, session_id: int, crops: Path, captures: Path, *, protect: bool = False,
                    unsaved=()) -> SessionTargets:
    """Tudo que pertence à sessão. A célula cujo mapa não se lê entra pela leitura dela: sobrando, contaria como à
    vista nas outras sessões (a que é de um mapa de outra sessão fica: só o `read_id` dela está errado). `unsaved`:
    mapas da sessão que ainda estão só na memória. A marca leva a identidade de cada linha, o custo dos mapas e o
    rótulo das células, mas não o tempo do mapa, que muda a cada segundo com o mapa aberto."""
    present = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    runs = db.execute("SELECT started_at, seed, cost_json FROM runs WHERE session_id = ? ORDER BY started_at, seed",
                      (session_id,)).fetchall()
    keys = {(started_at, seed) for started_at, seed, _ in runs}
    waiting = sorted({key for key in unsaved if key not in keys}, key=repr)
    ours = "EXISTS (SELECT 1 FROM runs WHERE runs.started_at = run_started_at AND runs.seed = run_seed AND runs.session_id = ?)"

    def ids(table: str, where: str, values: tuple) -> list[tuple[int]]:
        return db.execute(f"SELECT id FROM {table} WHERE {where} ORDER BY id", values).fetchall() if table in present else []

    cells = db.execute(f"""SELECT id, image, status, item_id FROM unknown_cells WHERE {ours}
        OR (read_id IN (SELECT id FROM inventory_reads WHERE session_id = ?)
            AND NOT EXISTS (SELECT 1 FROM runs WHERE runs.started_at = run_started_at AND runs.seed = run_seed
                            AND runs.session_id IS NOT ?)) ORDER BY id""", (session_id,) * 3).fetchall()
    reads = ids("inventory_reads", f"session_id = ? OR {ours}", (session_id, session_id))
    picks = ids("unique_picks", ours, (session_id,))
    notices = ids("notices", "session_id = ?", (session_id,))  # caixa de avisos da sessão (W1)
    root = crops.resolve()
    images = list(dict.fromkeys(Path(image) for _, image, _, _ in cells if _inside(root, image)))
    seeds = {seed for _, seed in keys}
    files = [f for f in capture_files(captures) if f.seed in seeds]
    doomed = sorted(path for path, owner in _owner_runs(db, files).items() if owner in keys)
    # Par PNG + JSON = uma captura; com a proteção, `captures` conta as que ficam. `maps`: o número da confirmação é o que
    # sai, com os mapas que nem dá para somar (run_check.py). `crops`: uma célula é um recorte, com ou sem o arquivo.
    total = len(runs) + len(waiting)
    counts = {"runs": total, "maps": total, "crops": len(cells),
              "captures": len({path.with_suffix("") for path in doomed}), "protected": protect}
    mark = _mark("session", session_id, protect, runs, waiting, cells, reads, picks, notices, [path.name for path in doomed])
    return SessionTargets(runs, [(cell[0],) for cell in cells], reads, picks, notices, images, doomed, counts, mark)


def forget_preview(db: sqlite3.Connection, session_id: int, crops: Path, captures: Path, *, protect: bool = False) -> dict:
    """O que a exclusão da sessão vai apagar (para a confirmação dizer o número)."""
    return session_targets(db, session_id, crops, captures, protect=protect).counts


def forget_session(db: sqlite3.Connection, session_id: int, crops: Path, captures: Path, *, protect: bool = False,
                   mark: object = UNCHECKED, unsaved=(), list_sessions: Callable[[], list[dict]] | None = None) -> dict | None:
    """Exclui a sessão inteira numa transação só: leituras, células, avisos, runs e a sessão. A lista é feita já com a
    trava de escrita: se a marca dela não é a que a confirmação mostrou (`mark`), nada sai e a resposta é None.
    Os arquivos (recortes e capturas da lista, nunca uma leitura nova da pasta) saem só depois do commit; uma falha ao
    apagar arquivo não desfaz o banco e volta na contagem `failed`. Com a proteção, as capturas da volta ficam.
    Se pedida, a lista das sessões restantes é lida antes de liberar a trava de escrita."""
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    with db:
        found = session_targets(db, session_id, crops, captures, protect=protect, unsaved=unsaved)
        if mark is not UNCHECKED and mark != found.mark:
            return None
        for table, rows in (("unknown_cells", found.cells), ("inventory_reads", found.reads),
                            ("unique_picks", found.picks), ("notices", found.notices)):
            if rows:
                db.executemany(f"DELETE FROM {table} WHERE id = ?", rows)
        db.execute("DELETE FROM runs WHERE session_id = ?", (session_id,))
        db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        db.execute("DELETE FROM settings WHERE key = ? AND value = ?", (ACTIVE_SETTING, str(session_id)))
        remaining = list_sessions() if list_sessions is not None else None
    doomed = [] if protect else found.captures
    crops_removed, captures_removed = _remove(found.images), _remove(doomed)
    result = {"runs": len(found.runs), "crops": crops_removed, "captures": captures_removed,
              "failed": len(found.images) + len(doomed) - crops_removed - captures_removed}
    if remaining is not None:
        result["sessions"] = remaining
    return result


def older_than(captures: Path, days: int, now: datetime) -> list[CaptureFile]:
    if days <= 0:
        return []
    limit = now.astimezone(UTC) - timedelta(days=days)
    return [f for f in capture_files(captures) if f.at < limit]


def prune_captures(captures: Path, days: int, now: datetime, *, protect: bool = False) -> int:
    """Apaga capturas da volta mais velhas que `days` dias (0 = guardar tudo; com a proteção da
    prova cega ligada, também não apaga nada)."""
    if protect:
        return 0
    return _remove(f.path for f in older_than(captures, days, now))


def captures_mark(files: list[CaptureFile], action: str, days: int | None, protected: bool) -> str:
    """Marca da confirmação das capturas: a ação, a retenção, a proteção mostrada e o nome de cada arquivo que sairia."""
    return _mark("captures", action, days, protected, sorted(f.path.name for f in files))


def remove_captures(files: list[CaptureFile]) -> list[CaptureFile]:
    """Apaga só os arquivos dados (os que a confirmação mostrou) e devolve os que saíram."""
    return [f for f in files if _remove([f.path])]


def capture_count(files: list[CaptureFile]) -> int:
    return len({f.path.with_suffix("") for f in files})  # par PNG + JSON = uma captura


def capture_preview(db: sqlite3.Connection | None, captures: Path, days: int | None, now: datetime,
                    files: list[CaptureFile] | None = None) -> dict:
    """O que sairia: as capturas mais velhas que `days` dias (None = todas). Uma captura é o par
    PNG + JSON da mesma volta; `files` conta os arquivos. Mapas e sessões vêm das runs donas das
    capturas; datas em ISO (UTC), formatadas na tela no fuso do jogador."""
    if files is None:
        files = capture_files(captures) if days is None else older_than(captures, days, now)
    owners = set(_owner_runs(db, files).values()) if db is not None and files else set()
    sessions = set()
    for started_at, seed in owners:
        row = db.execute("SELECT session_id FROM runs WHERE started_at = ? AND seed = ?", (started_at, seed)).fetchone()
        if row and row[0] is not None:
            sessions.add(row[0])
    times = sorted(f.at for f in files)
    return {"captures": capture_count(files), "files": len(files), "runs": len(owners), "sessions": len(sessions),
            "oldest": times[0].isoformat() if times else None, "newest": times[-1].isoformat() if times else None}


def removed_text(files: int) -> MessageText:
    return (message_text("engine.data.capture_removed") if files == 1
            else message_text("engine.data.captures_removed", files=files))


def clear_captures(captures: Path) -> int:
    """Apaga todas as capturas da volta, sem perguntar (o comando da tela passa pela confirmação)."""
    return len(remove_captures(capture_files(captures)))


def usage(captures: Path, crops: Path) -> dict:
    """Quantos arquivos e bytes ocupam as capturas e os recortes."""
    def size(paths) -> tuple[int, int]:
        total = count = 0
        for path in paths:
            try:
                total += path.stat().st_size
                count += 1
            except OSError:
                continue
        return count, total

    files = capture_files(captures)
    capture_count, capture_bytes = size(f.path for f in files)
    capture_sets = len({f.path.with_suffix("") for f in files})  # par PNG + JSON = uma captura (como na prévia)
    try:
        crop_paths = [p for p in crops.iterdir() if p.suffix == ".png"]
    except OSError:
        crop_paths = []
    crop_count, crop_bytes = size(crop_paths)
    return {"captures": capture_count, "capture_sets": capture_sets, "capture_bytes": capture_bytes,
            "crops": crop_count, "crop_bytes": crop_bytes}
