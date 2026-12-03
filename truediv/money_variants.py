"""Refinos do leitor monetário depois do NCC: variantes pelo algarismo romano e gêmeos.

- VariantResolver: famílias de nomes com o mesmo nome-base (sem Greater/Perfect/
  "(Level N)") e a MESMA arte (hash igual ou NCC 32x32 >= SAME_ART). Ex.: Regal Orb /
  Greater Regal Orb / Perfect Regal Orb; Uncut Skill Gem (Level 1..20). O membro sai do
  algarismo do canto (roman.read_level): "(Level N)" = N, Greater = II, Perfect = III.
  Sem leitura segura, fica o previsto. Waystones normais têm arte por tier: fora daqui.
- TwinTieBreaker: o NCC do leitor esconde os cantos (pilha, usos, tier), mas nas chaves
  de relicário o que distingue os ícones é o emblema do canto. Entre ícones gêmeos (NCC
  32x32 >= TWIN), refaz a comparação sem esconder os cantos; troca só com vantagem clara.
- Waystones (no MoneyReader): cada tier tem arte própria (a antiga do trade/RePoE e a
  nova do poe2db, que competem como o mesmo item); o algarismo do tier só troca o tier
  quando a arte do tier lido empata com a vencedora (artes iguais ou quase iguais).

Os critérios foram avaliados com inventários de desenvolvimento.
"""

import hashlib
from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np

from .image_file import read_image
from .level_families import LEVEL, cheapest
from .roman import read_level

PREFIX = {"Greater ": 2, "Perfect ": 3}
SAME_ART = 0.95
TWIN = 0.90
TWIN_MARGIN = 0.02
EMBLEM_SPREAD = 40  # diferença (0-255) entre as artes gêmeas para o pixel contar como emblema
EMBLEM_MIN_PIXELS = 40


def numeral_of(name: str) -> int | None:
    m = LEVEL.search(name)
    if m:
        return int(m.group(1))
    return next((n for p, n in PREFIX.items() if name.startswith(p)), None)


def base_name(name: str) -> str:
    name = LEVEL.sub("", name)
    return next((name[len(p):] for p in PREFIX if name.startswith(p)), name)


def _rgba(path: Path) -> np.ndarray | None:
    img = read_image(path, cv2.IMREAD_UNCHANGED)
    if img is None:
        return None
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
    if img.shape[2] == 3:
        img = np.dstack([img, np.full(img.shape[:2], 255, np.uint8)])
    return img


def thumb(path: Path) -> np.ndarray | None:
    """Miniatura 32x32 em cinza (arte sobre fundo preto), centrada e normalizada."""
    img = _rgba(path)
    return None if img is None else thumb_rgba(img)


def thumb_rgba(img: np.ndarray) -> np.ndarray:
    rgb = (img[:, :, :3] * (img[:, :, 3:] / 255.0)).astype(np.uint8)
    return _normalized_thumb(cv2.cvtColor(rgb, cv2.COLOR_BGR2GRAY))


def outline_thumb_rgba(img: np.ndarray) -> np.ndarray:
    """Miniatura normalizada do alfa original do ícone."""
    return _normalized_thumb(img[:, :, 3])


def _normalized_thumb(channel: np.ndarray) -> np.ndarray:
    vector = cv2.resize(channel, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
    vector -= vector.mean()
    return vector / (np.linalg.norm(vector) + 1e-6)


class VariantResolver:
    # Cotação de um nome (div), ligada pelo UniqueReader. Nas famílias só por "(Level N)" (gemas Uncut, Flux), sem
    # romano legível ou com um nível que a família não tem, vale o membro mais barato (level_families); sem
    # cotação ligada (medidas), o menor nível, como antes.
    price: Callable[[str], float | None] | None = None

    def __init__(self, named_icons, thumbs: dict | None = None) -> None:
        """named_icons: (nome, caminho do ícone) das artes monetárias."""
        icon: dict[str, Path] = {}
        for name, path in named_icons:
            if Path(path).exists() and not name.startswith("[DNT"):
                icon.setdefault(name, Path(path))
        groups: dict[str, list[str]] = {}
        for name in icon:
            groups.setdefault(base_name(name), []).append(name)
        thumbs = thumbs if thumbs is not None else {}
        self.family: dict[str, dict[int | None, str]] = {}
        for names in groups.values():
            if len(names) < 2:
                continue
            digest = {n: hashlib.sha256(icon[n].read_bytes()).hexdigest() for n in names}
            for n in names:
                if n not in thumbs:
                    thumbs[n] = thumb(icon[n])
            parent = {n: n for n in names}

            def find(x):
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x

            for i, a in enumerate(names):
                for b in names[i + 1:]:
                    ta, tb = thumbs[a], thumbs[b]
                    if digest[a] == digest[b] or (ta is not None and tb is not None and float(ta @ tb) >= SAME_ART):
                        parent[find(a)] = find(b)
            comps: dict[str, list[str]] = {}
            for n in names:
                comps.setdefault(find(n), []).append(n)
            for comp in comps.values():
                members: dict[int | None, str] = {}
                for n in sorted(comp, key=len):
                    members.setdefault(numeral_of(n), n)
                if len(members) >= 2:
                    for n in comp:
                        self.family[n] = members

    def resolve(self, name: str, cell: np.ndarray) -> str:
        """Membro pelo algarismo do canto. Entre artes iguais, o NCC escolhia um membro qualquer, às vezes o mais
        alto (amostra de medição: Exalted Orb → Perfect, Uncut L14 → L20).
        - Greater/Perfect (a base não tem algarismo): sem algarismo legível, a base.
        - Só por "(Level N)": sem algarismo legível, ou com um nível que a família não tem, o mais barato pela
          cotação (`price`); sem cotação, o menor nível. Na gema Uncut Skill o nível 1 cotava 0,78 div e o mais
          barato 0,0016: o menor nível não é o mais barato."""
        members = self.family.get(name)
        if not members:
            return name
        level = read_level(cell)
        if None in members:
            return members[None] if level is None else members.get(level, name)
        if level in members:
            return members[level]
        if self.price is None:
            return members[min(members)] if level is None else name
        return cheapest(members, self.price)


class TwinTieBreaker:
    def __init__(self, arts, thumbs: dict | None = None) -> None:
        """arts: Art monetárias (nome, caminho)."""
        thumbs = thumbs if thumbs is not None else {}
        self.arts, vectors = [], []
        for a in arts:
            t = thumbs.get(a.name)
            if t is None:
                t = thumbs[a.name] = thumb(a.path)
            if t is not None:
                self.arts.append(a)
                vectors.append(t)
        self.thumbs = np.stack(vectors) if vectors else np.zeros((0, 1024), np.float32)
        self.by_name: dict[str, list[int]] = {}
        for i, a in enumerate(self.arts):
            self.by_name.setdefault(a.name, []).append(i)  # um nome pode ter várias artes (antiga e nova)
        self._templates: dict = {}
        self._plans: dict = {}  # (nome, tamanho) -> o que não depende do recorte (_plan)

    def _template(self, i: int, size: int):
        key = (i, size)
        if key not in self._templates:
            t = cv2.resize(_rgba(self.arts[i].path), (size, size), interpolation=cv2.INTER_AREA)
            self._templates[key] = (np.ascontiguousarray(t[:, :, :3]), cv2.merge([(t[:, :, 3] > 160).astype(np.uint8)] * 3))
        return self._templates[key]

    def resolve(self, art, region: np.ndarray, size: int):
        """Devolve a Art vencedora entre os gêmeos (a própria, se nenhum vence com folga).

        A comparação é feita SÓ nos pixels em que as artes candidatas diferem (o emblema do
        canto nas chaves de relicário: estrela branca da Twilight x esfera vermelha da
        Arbiter's), por nome e com a melhor arte de cada um. No emblema a folga é ~0,10;
        na arte inteira era 0,007–0,045. Artes idênticas não têm pixel diferente: fica a
        original (Djinn / Test of Strength Barya)."""
        plan = self._plan(art.name, size)
        if plan is None:
            return art
        names, temps, mask3 = plan
        best: dict[str, tuple[float, int]] = {}
        for n in names:
            for j in self.by_name[n]:
                res = cv2.matchTemplate(region, temps[j][0], cv2.TM_CCOEFF_NORMED, mask=mask3)
                res[~np.isfinite(res)] = -1
                best[n] = max(best.get(n, (-2.0, j)), (float(res.max()), j))
        mine = best.pop(art.name)[0]
        value, j = max(best.values())
        return self.arts[j] if value > mine + TWIN_MARGIN else art

    def _plan(self, name: str, size: int):
        """Rivais, moldes e máscara do emblema de um nome: só dependem do nome e do tamanho, não do recorte,
        então são calculados uma vez (antes, a cada leitura). None: sem rival ou sem emblema que distinga."""
        key = (name, size)
        if key not in self._plans:
            self._plans[key] = self._build_plan(name, size)
        return self._plans[key]

    def _build_plan(self, name: str, size: int):
        own = self.by_name.get(name)
        if not own:
            return None
        sims = (self.thumbs @ self.thumbs[own].T).max(axis=1)
        rivals = sorted({self.arts[j].name for j in np.flatnonzero(sims >= TWIN)} - {name})
        if not rivals:
            return None
        names = [name] + rivals
        ids = [j for n in names for j in self.by_name[n]]
        temps = {j: self._template(j, size) for j in ids}
        stack = np.stack([temps[j][0].astype(np.int16) for j in ids])
        solid = np.all(np.stack([temps[j][1][:, :, 0] > 0 for j in ids]), axis=0)
        spread = (stack.max(axis=0) - stack.min(axis=0)).max(axis=2)
        mask = ((spread > EMBLEM_SPREAD) & solid).astype(np.uint8)
        if int(mask.sum()) < EMBLEM_MIN_PIXELS:
            return None  # artes iguais (ou quase): nada distingue, fica a leitura original
        return names, temps, cv2.merge([mask] * 3)
