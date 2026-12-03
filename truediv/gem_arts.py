"""Biblioteca de artes de gema (RePoE PoE 2) para o leitor monetário e o veto de gema.

Gemas de habilidade, suporte e meta não são monetárias nem únicas, mas a arte delas
lembra anéis, amuletos e runas. Entram no leitor monetário como grupo "não monetário"
(a moeda precisa vencer a gema) e servem ao veto de gema do teste de único (em uma medição:
veta 12 de 13 falsos únicos da web; no nativo, o maior NCC de gema num único
verdadeiro é 0,665, contra 0,89–0,93 em gemas reais).

As gemas de valor (Lineage, Uncut) com preço ficam de fora daqui: elas são monetárias
e vêm do catálogo do feed.
"""

import json
import re
from pathlib import Path
from threading import Event, Thread
from urllib.parse import quote

from .base_catalog import SOURCE
from .engine_guard import keep_running
from .feed_http import ERRORS, get_bytes, get_json
from .image_file import sweep_partials, write_atomic
from .money_reader import Art

GEM_CLASSES = ("Active Skill Gem", "Meta Skill Gem", "Support Skill Gem")
_LIST_MAX_BYTES = 16 * 1024 * 1024
_ICON_MAX_BYTES = 1024 * 1024
_PNG = b"\x89PNG\r\n\x1a\n"
_CHECK_SECONDS = 24 * 3600


def _stem(dds: str) -> str:
    return re.sub(r"\W+", "_", dds.split("/")[-1].removesuffix(".dds"))


def gem_index(payload: dict) -> dict[str, tuple[str, str, str]]:
    """stem da arte → (nome, classe, caminho .dds) das gemas lançadas."""
    out = {}
    for row in payload.values():
        dds = (row.get("visual_identity") or {}).get("dds_file")
        if row.get("item_class") in GEM_CLASSES and row.get("release_state") == "released" and dds:
            out.setdefault(_stem(dds), (str(row["name"]), str(row["item_class"]), dds))
    return out


class GemArtLibrary:
    def __init__(self, directory: Path) -> None:
        self.directory = directory / ".cache" / "gems"
        self.art_dir = self.directory / "art"
        self.index_path = self.directory / "gem_index.json"
        self.stop = Event()

    def _index(self) -> dict:
        try:
            return json.loads(self.index_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {}

    def arts(self) -> list[Art]:
        """Gemas com arte já baixada, como artes não monetárias do leitor."""
        out = []
        for stem, row in self._index().items():
            path = self.art_dir / f"{stem}.png"
            if path.exists():
                out.append(Art(row[0], False, "Gem", path))
        return out

    def sync(self) -> tuple[int, int]:
        """Atualiza o índice pelo RePoE e baixa as artes que faltam; (baixadas, falhas)."""
        payload, _ = get_json(f"{SOURCE}/base_items.min.json", _LIST_MAX_BYTES)
        if not isinstance(payload, dict):
            raise ValueError("base_items.min.json do RePoE em formato inesperado")
        index = gem_index(payload)
        self.art_dir.mkdir(parents=True, exist_ok=True)
        done = failed = 0
        for stem, (_, _, dds) in index.items():
            target = self.art_dir / f"{stem}.png"
            if target.exists() or self.stop.is_set():
                continue
            try:
                raw, _ = get_bytes(f"{SOURCE}/{quote(dds.removesuffix('.dds'))}.png", _ICON_MAX_BYTES,
                                   accept="image/png")
                if not raw or not raw.startswith(_PNG):
                    raise ValueError("arte de gema não é PNG")
                write_atomic(target, raw)
                done += 1
            except ERRORS:
                failed += 1
        write_atomic(self.index_path, json.dumps({k: list(v) for k, v in index.items()}, ensure_ascii=False).encode())
        return done, failed

    def start(self, log) -> None:
        Thread(target=self._run, args=(log,), name="gem-arts", daemon=True).start()

    def _run(self, log) -> None:
        for folder in (self.directory, self.art_dir):  # o que um motor morto deixou
            sweep_partials(folder)
        while not self.stop.is_set():
            keep_running(lambda: self._sync_once(log), "Artes de gema")  # erro não previsto: pilha no log (F8)
            self.stop.wait(_CHECK_SECONDS)

    def _sync_once(self, log) -> None:
        try:
            done, failed = self.sync()
            if done or failed:
                log(f"Artes de gema: {done} baixadas, {failed} falharam.")
        except ERRORS as error:
            log(f"Artes de gema indisponíveis ({type(error).__name__}); mantendo o cache.")
