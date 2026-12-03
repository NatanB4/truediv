"""Semente do motor empacotado: catálogo, ícones e modelos copiados do pacote para `%APPDATA%\\TrueDiv\\data`.

- O build grava um manifesto (`seed/manifest.json`) com o tamanho e o sha256 de cada arquivo de `cache/` e `models/`.
- A cópia é atômica: grava `<arquivo>.<processo>-<sorteio>.seed-tmp` na mesma pasta e só então faz `os.replace`. Um
  motor morto no meio deixa no máximo o `.seed-tmp` (a abertura seguinte apaga, menos o de um processo que ainda está
  vivo), nunca um arquivo parcial no lugar do certo. O nome é único por cópia: com um nome comum, um segundo motor truncava o temporário do primeiro e, se morresse,
  o primeiro publicava meio arquivo e o carimbava como conferido.
- `fsync` (contra queda de energia) em todo arquivo de `FSYNC_MIN_BYTES` ou mais; com 0, o padrão, em todos. Um
  arquivo copiado sem `fsync` ficaria no carimbo como não confirmado e teria o hash conferido uma vez na abertura
  seguinte: numa queda de energia, o carimbo pode chegar ao disco antes dos dados, e um ícone zerado com tamanho
  e data certos passaria no `stat`. Medido com a semente do build e o antivírus ligado: `fsync` em todos dá 11,4 s
  na primeira cópia e 1 s depois; `fsync` só a partir de 1 MB dá 8,5 s, mas a conferência leva 20,2 s na
  abertura seguinte.
- Depois de cada cópia bem-sucedida, um carimbo (`data/.seed-state.json`) guarda o tamanho, a data e o sha256 do
  que foi copiado. Na abertura, arquivo confirmado com tamanho e data iguais ao carimbo não é lido (só um `stat`);
  o hash só é calculado quando divergem, quando não está confirmado, quando não há carimbo (instalações antigas)
  ou no modo "Reparar dados". O carimbo só é regravado quando algo mudou.
- Cada entrada do manifesto é validada (`safe_destination`): nada fora de `cache/` e `models/` dentro de `data/`.
- Só arquivo da semente ou corrompido é recopiado. O motor atualiza os JSON de catálogo (`catalog.json`,
  `uniques.json`...): um JSON válido diferente da semente é dele e fica. Ícones e modelos o motor nunca reescreve,
  então um binário diferente do manifesto está corrompido.
- Tudo acima é do app instalado. No desenvolvimento, o motor usa só o `fill_missing` (`truediv/dev_seed.py`): cria
  o que falta em `data/` e nunca sobrescreve, apaga nem grava carimbo.
"""

from contextlib import suppress
import ctypes
from dataclasses import dataclass, field
import errno
import hashlib
import json
import os
from pathlib import Path
import re
from secrets import token_hex
import shutil
from time import sleep

SEED_FOLDERS = ("cache", "models")  # só catálogo e modelos: nada fora destas pastas vai para os dados do usuário
MANIFEST_NAME = "manifest.json"
STATE_NAME = ".seed-state.json"
TMP_SUFFIX = ".seed-tmp"
_OWNER = re.compile(r"\.([0-9]{1,10})-[0-9a-f]{12}" + re.escape(TMP_SUFFIX) + "$")  # o processo no nome (_temporary)
MANIFEST_VERSION = 1
_CHUNK = 1 << 20
# Só valem juntos: completar a metade que falta ao lado de outra versão trocaria as classes do ensemble em silêncio.
PAIRS = (("models/unique_ensemble.npz", "models/unique_ensemble_classes.json"),)
_PAUSES = (0.02, 0.05, 0.1, 0.2, 0.4)  # espera entre as tentativas de uma troca de nome negada
_patience = [3.0]  # segundos de espera no processo inteiro: pasta negada de vez não trava a abertura em 4.054 arquivos
FSYNC_MIN_BYTES = 0  # fsync em todos (decisão de 2026-11-28): sai mais barato que conferir os pequenos depois


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(_CHUNK):
            digest.update(block)
    return digest.hexdigest()


def build_manifest(seed: Path) -> dict:
    """Tamanho e sha256 de cada arquivo de `cache/` e `models/` da semente (caminhos relativos com `/`)."""
    files = {}
    for folder in SEED_FOLDERS:
        for path in sorted((seed / folder).rglob("*")):
            if path.is_file():
                files[path.relative_to(seed).as_posix()] = {"size": path.stat().st_size, "sha256": file_sha256(path)}
    return {"version": MANIFEST_VERSION, "files": files}


def _temporary(path: Path) -> Path:
    """Nome de temporário que nenhuma outra cópia usa, com o sufixo que o `sweep_temporaries` apaga."""
    return path.with_name(f"{path.name[:60]}.{os.getpid()}-{token_hex(6)}{TMP_SUFFIX}")


def _publish(swap, tmp: Path, destination: Path) -> None:
    """Troca de nome que espera quem ainda segura o arquivo. No Windows, um motor morto há instantes (ou o antivírus)
    ainda está com o `.seed-tmp` aberto, e a troca dá `PermissionError`: a abertura seguinte ficava sem o arquivo."""
    for pause in _PAUSES:
        if _patience[0] < pause:
            break
        try:
            return swap(tmp, destination)
        except PermissionError:
            _patience[0] -= pause
            sleep(pause)
    swap(tmp, destination)


def _write_json_atomic(path: Path, payload: dict, indent: int | None = None) -> None:
    tmp = _temporary(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = tmp.open("x", encoding="utf-8", newline="\n")  # fora do try: só apaga o temporário que criou
    try:
        with stream:
            json.dump(payload, stream, ensure_ascii=False, indent=indent)
            stream.flush()
            os.fsync(stream.fileno())
        _publish(os.replace, tmp, path)
    except BaseException:
        with suppress(OSError):  # o erro que sai é o da escrita
            tmp.unlink()
        raise


def write_manifest(seed: Path, out: Path, indent: int | None = None) -> dict:
    manifest = build_manifest(seed)
    _write_json_atomic(out, manifest, indent)
    return manifest


def _publish_new(tmp: Path, destination: Path) -> None:
    """Troca de nome que nunca sobrescreve: `FileExistsError` se o destino existe, mesmo criado agora há pouco."""
    if os.name == "nt":
        os.rename(tmp, destination)  # no Windows o rename recusa destino existente
    else:
        os.link(tmp, destination)
        tmp.unlink()


def atomic_copy(source: Path, destination: Path, copy=shutil.copyfileobj, overwrite: bool = True) -> bool:
    """Copia para um temporário só desta cópia e `os.replace` (com `fsync` antes, a partir de `FSYNC_MIN_BYTES`). Se falhar
    no meio, o destino fica como estava. Devolve se houve `fsync` (dado confirmado no disco).
    `overwrite` False: só cria; `FileExistsError` se o destino já existe."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = _temporary(destination)
    with source.open("rb") as src:
        dst = tmp.open("xb")  # fora do try: só apaga o temporário que criou
        try:
            with dst:
                copy(src, dst)
                dst.flush()
                synced = dst.tell() >= FSYNC_MIN_BYTES
                if synced:
                    os.fsync(dst.fileno())
            _publish(os.replace if overwrite else _publish_new, tmp, destination)
        except BaseException:
            with suppress(OSError):  # o erro que sai é o da cópia
                tmp.unlink()
            raise
    return synced


def safe_destination(rel: object, target: Path, resolved: dict[Path, Path] | None = None) -> Path | None:
    """Destino de uma entrada do manifesto, ou None se ela sair das pastas da semente: nada de `..`, caminho
    absoluto, letra de disco, barra invertida nem primeira pasta fora de `SEED_FOLDERS`, e o destino resolvido
    (junções e links inclusive) fica dentro de `target`. `resolved`: cache das pastas já resolvidas (o `resolve`
    do Windows abre a pasta; por arquivo, custava segundos nos 4.054 da semente)."""
    if not isinstance(rel, str) or not rel or "\\" in rel or ":" in rel or rel.startswith("/"):
        return None
    parts = rel.split("/")
    if parts[0] not in SEED_FOLDERS or len(parts) < 2 or any(part in ("", ".", "..") for part in parts):
        return None
    destination = target / Path(*parts)
    cache = {} if resolved is None else resolved
    for folder in (target, destination.parent):
        if folder not in cache:
            cache[folder] = folder.resolve()
    if not (cache[destination.parent] / destination.name).is_relative_to(cache[target]):
        return None
    return destination


def _alive(pid: int) -> bool:
    """O processo existe e não terminou? Na dúvida (sem permissão para olhar), existe."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except (ProcessLookupError, OverflowError):
            return False
        except OSError:
            pass
        return True
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return ctypes.get_last_error() == 5  # acesso negado: existe, é de outro usuário
    try:
        return kernel.WaitForSingleObject(ctypes.c_void_p(handle), 0) != 0  # 0: já terminou
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def _in_use(path: Path) -> bool:
    owner = _OWNER.search(path.name)
    return owner is not None and int(owner[1]) < 2**32 and _alive(int(owner[1]))  # acima disso não é pid: o ctypes recusa


def sweep_temporaries(target: Path) -> int:
    """Apaga os `.seed-tmp` que um motor morto no meio da cópia deixou para trás. O de um motor vivo fica: apagá-lo entre
    o fim da cópia e a troca de nome deixava o outro sem o arquivo."""
    removed = 0
    leftovers = list(target.glob(STATE_NAME + "*" + TMP_SUFFIX))
    leftovers += [path for folder in SEED_FOLDERS for path in (target / folder).rglob("*" + TMP_SUFFIX)]
    for path in leftovers:
        try:
            if path.is_file() and not _in_use(path):
                path.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def _valid_json(path: Path) -> bool:
    try:
        json.loads(path.read_bytes())
    except (OSError, ValueError):  # UnicodeDecodeError e JSONDecodeError são ValueError
        return False
    return True


def _corrupt(path: Path, rel: str) -> bool:
    """Conteúdo já sabido diferente da semente: o JSON válido é do motor; o resto está corrompido."""
    return not rel.endswith(".json") or not _valid_json(path)


@dataclass
class SyncReport:
    copied: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)  # JSON atualizado pelo motor: fica
    hashed: int = 0
    swept: int = 0  # .seed-tmp de uma cópia interrompida, apagados
    bad_bundle: list[str] = field(default_factory=list)  # arquivo do próprio pacote diferente do manifesto
    errors: list[str] = field(default_factory=list)

    def summary(self) -> dict:
        return {"copied": len(self.copied), "kept": len(self.kept), "hashed": self.hashed, "swept": self.swept,
                "bad_bundle": self.bad_bundle, "errors": self.errors}


def _load_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"files": {}}
    return state if isinstance(state, dict) and isinstance(state.get("files"), dict) else {"files": {}}


def _stamp(destination: Path, sha256: str, owner: str, verified: bool = True) -> dict:
    """`verified` False: copiado sem `fsync`; o hash é conferido uma vez na abertura seguinte (uma queda de
    energia pode deixar o arquivo zerado com tamanho e data certos, e o carimbo já no disco)."""
    stat = destination.stat()
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "sha256": sha256, "owner": owner,
            "verified": verified}


def _decide(destination: Path, rel: str, entry: dict, stamp: dict | None, repair: bool, report: SyncReport):
    """('copy' | 'ok' | 'engine', sha256 do destino ou None)."""
    if not destination.is_file():
        return "copy", None
    stat = destination.stat()
    untouched = (bool(stamp) and stamp.get("verified", False) and stamp.get("size") == stat.st_size
                 and stamp.get("mtime_ns") == stat.st_mtime_ns)
    if untouched and not repair:
        if stamp.get("owner") == "engine" or stamp.get("sha256") == entry["sha256"]:
            return "ok", None
        return "copy", None  # semente nova e o arquivo continua igual à anterior
    report.hashed += 1
    digest = file_sha256(destination)
    if digest == entry["sha256"]:
        return "ok", digest
    if stamp and stamp.get("owner") == "seed" and digest == stamp.get("sha256"):
        return "copy", digest  # ainda é a semente anterior (só a data mudou, ou não estava confirmado)
    if _corrupt(destination, rel):
        return "copy", digest
    return "engine", digest


def sync_seed(seed: Path, manifest: dict, target: Path, repair: bool = False) -> SyncReport:
    """Deixa `target` (a pasta `data` do usuário) com a semente do pacote, sem tocar no que o motor atualizou.
    `repair`: confere tudo pelo hash, inclusive os arquivos do próprio pacote."""
    report = SyncReport(swept=sweep_temporaries(target))
    state_path = target / STATE_NAME
    entries = manifest.get("files", {})
    old = _load_state(state_path)["files"]
    stamps = {rel: stamp for rel, stamp in old.items() if rel in entries and isinstance(stamp, dict)}
    dirty = len(stamps) != len(old)  # entradas que saíram do manifesto somem do carimbo
    resolved: dict[Path, Path] = {}
    for rel, entry in entries.items():
        destination = safe_destination(rel, target, resolved)
        if destination is None or not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str):
            report.errors.append(f"{rel!r}: entrada inválida no manifesto")
            continue
        source = seed / rel
        try:
            action, digest = _decide(destination, rel, entry, stamps.get(rel), repair, report)
            if action in ("ok", "engine"):
                if action == "engine":
                    report.kept.append(rel)
                if digest is not None:
                    stamp = _stamp(destination, digest, "seed" if action == "ok" else "engine")
                    dirty = dirty or stamp != stamps.get(rel)
                    stamps[rel] = stamp
                continue
            if repair and file_sha256(source) != entry["sha256"]:
                report.bad_bundle.append(rel)
                continue
            synced = atomic_copy(source, destination)
            stamps[rel] = _stamp(destination, entry["sha256"], "seed", verified=synced)
            report.copied.append(rel)
            dirty = True
        except OSError as error:
            report.errors.append(f"{rel}: {type(error).__name__}")
    if dirty:  # abertura sem mudança não regrava o carimbo
        try:
            _write_json_atomic(state_path, {"version": MANIFEST_VERSION, "files": stamps})
        except OSError as error:
            report.errors.append(f"{STATE_NAME}: {type(error).__name__}")
    return report


@dataclass
class FillReport:
    copied: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # fora de data/ (junção) ou par de outra versão: não toca
    errors: list[str] = field(default_factory=list)


def missing_entries(manifest: dict, target: Path) -> list[str]:
    """Entradas do manifesto sem nada com esse nome em `target`. Só lista as pastas (um `scandir` por pasta), sem
    abrir arquivo: com tudo no lugar, custa milissegundos."""
    folders: dict[str, list[str]] = {}
    for rel in manifest["files"]:
        folder, _, name = rel.rpartition("/")
        folders.setdefault(folder, []).append(name)
    missing = []
    for folder, names in folders.items():
        try:
            with os.scandir(target / folder) as entries:
                present = {entry.name for entry in entries}
        except (FileNotFoundError, NotADirectoryError):
            present = set()
        missing += [f"{folder}/{name}" for name in names if name not in present]
    return missing


def _pair_of_another_version(rel: str, entries: dict, target: Path) -> bool:
    other = next((b if rel == a else a for a, b in PAIRS if rel in (a, b)), None)
    if other is None or not (target / other).is_file():
        return False
    return file_sha256(target / other) != entries.get(other, {}).get("sha256")


def fill_missing(seed: Path, manifest: dict, target: Path, on_start=None) -> FillReport:
    """Desenvolvimento: cria em `target` só o que falta. Nunca sobrescreve nem apaga o que já existe, mesmo
    diferente da semente, nem quando o arquivo aparece no meio da cópia. `on_start(n)`: avisa antes de copiar."""
    report = FillReport()
    entries = manifest["files"]
    missing = missing_entries(manifest, target)
    if missing and on_start:
        on_start(len(missing))
    resolved: dict[Path, Path] = {}
    for rel in missing:
        entry, destination = entries[rel], safe_destination(rel, target, resolved)
        source = seed / rel
        try:
            if destination is None or _pair_of_another_version(rel, entries, target):
                report.skipped.append(rel)
            elif not isinstance(entry, dict) or file_sha256(source) != entry.get("sha256"):
                report.errors.append(f"{rel}: diferente do manifesto")  # ninguém refaz depois: errado não entra
            else:
                atomic_copy(source, destination, overwrite=False)
                report.copied.append(rel)
        except OSError as error:
            if isinstance(error, FileExistsError) and os.path.lexists(destination):
                continue  # apareceu no meio da cópia: fica o que está lá
            report.errors.append(f"{rel}: {type(error).__name__}")
            if error.errno == errno.ENOSPC:
                break
    return report


def load_manifest(path: Path) -> dict | None:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return manifest if isinstance(manifest, dict) and isinstance(manifest.get("files"), dict) else None
