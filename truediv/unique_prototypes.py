"""Protótipos para os únicos que entraram no catálogo depois do treino da cabeça.

A cabeça ArcFace (e as 3 cabeças do ensemble) só têm classe para as artes do treino: um
único novo (ex.: Thunderstep) nunca entraria na lista curta. Sem treinar nada, cada arte nova
ganha um protótipo calculado do próprio ícone: N exemplos sintéticos leves (os mesmos de
`unique_ml.synthesize`: fundo, escala, deslocamento, brilho, sockets e JPEG), as mesmas
características do MobileNetV2, projetadas em cada cabeça, média normalizada. Semente fixa
pela arte: o mesmo ícone dá sempre o mesmo protótipo.
"""

import os
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path

import cv2
import numpy as np

from .image_file import read_image
from .unique_catalog_fixes import fixed_icon, size_fixes
from .unique_ml import synthesize

N_SYNTH = 24  # exemplos sintéticos por arte nova


@dataclass
class NewArt:
    icon: str  # caminho relativo à pasta de cache, como em UniqueHead.icons
    path: Path
    names: list[str]
    size: tuple[int, int]


def _relative(path: Path, cache: Path) -> str | None:
    """Caminho do ícone relativo à pasta de cache. Primeiro sem resolver ligações: com uma subpasta do cache
    ligada a outro lugar (junção `data/cache/.cache` de uma worktree), `resolve()` levava o ícone para fora da
    pasta, nenhuma arte nova ganhava protótipo e os únicos novos sumiam sem aviso (14 artes; Thunderstep e The
    Fallen Formation nas amostras de medição, medidos numa worktree de integração em 2026-11-27)."""
    for icon, root in ((Path(os.path.abspath(path)), Path(os.path.abspath(cache))), (path.resolve(), cache.resolve())):
        try:
            return icon.relative_to(root).as_posix()
        except ValueError:
            continue
    return None


def pending(known_icons: list[str], known_names: list[list[str]], catalog, cache: Path,
            skip: set[str] = frozenset()) -> tuple[list[NewArt], dict[int, list[str]]]:
    """Artes do catálogo sem classe na cabeça (com o ícone já baixado) e nomes novos de artes
    que a cabeça já conhece (o mesmo ícone com outro nome)."""
    index = {icon: k for k, icon in enumerate(known_icons)}
    new: dict[str, NewArt] = {}
    renamed: dict[int, list[str]] = {}
    for item in sorted(list(catalog.items.values()), key=lambda i: i.id):
        path = catalog.icon_path(item)
        icon = _relative(path, cache)
        if icon is None or icon in skip:
            continue
        k = index.get(icon)
        if k is not None:
            if item.name not in known_names[k] and item.name not in renamed.get(k, []):
                renamed.setdefault(k, []).append(item.name)
            continue
        if not path.exists():
            continue  # o ícone ainda vai ser baixado: entra numa próxima rodada
        art = new.setdefault(icon, NewArt(icon, path, [], (int(item.width), int(item.height))))
        if item.name not in art.names:
            art.names.append(item.name)
    for fix in size_fixes():  # tamanho na grade corrigido (unique_catalog_fixes): a mesma arte, no quadro certo
        sources = sorted({catalog.icon_path(i) for i in list(catalog.items.values()) if i.name == fix.name})
        for source in sources:
            if not source.exists():
                continue
            path = fixed_icon(source, fix, source.parent.parent / "fixed")
            icon = _relative(path, cache) if path is not None else None
            if icon is None or icon in skip or icon in index:
                continue
            art = new.setdefault(icon, NewArt(icon, path, [], fix.size))
            if fix.name not in art.names:
                art.names.append(fix.name)
    return list(new.values()), renamed


def synthetic_examples(art: NewArt, n: int = N_SYNTH) -> list[np.ndarray]:
    rgba = read_image(art.path, cv2.IMREAD_UNCHANGED)
    if rgba is None or rgba.ndim != 3 or rgba.shape[2] != 4:
        return []
    rng = np.random.default_rng(int.from_bytes(sha256(art.icon.encode()).digest()[:8], "little"))
    return [synthesize(rgba, *art.size, rng) for _ in range(n)]


def prototype(projected: np.ndarray) -> np.ndarray:
    """Média normalizada dos exemplos já projetados numa cabeça."""
    mean = projected.mean(axis=0)
    return (mean / (np.linalg.norm(mean) + 1e-8)).astype(np.float32)


@dataclass
class Prototypes:
    """Artes novas prontas para entrar: protótipo na cabeça do app e em cada cabeça do ensemble."""
    arts: list[NewArt]
    renamed: dict[int, list[str]]
    head: np.ndarray  # (artes novas, 256)
    ensemble: list[np.ndarray] | None  # por cabeça: (artes novas, dimensão da cabeça)


def build(arts: list[NewArt], renamed: dict[int, list[str]], head, ensemble, embedder) -> tuple[Prototypes, list[NewArt]]:
    """Calcula os protótipos; devolve também as artes cujo ícone não serve (sem alfa)."""
    ok, bad, heads, ens = [], [], [], []
    for art in arts:
        examples = synthetic_examples(art)
        if not examples:
            bad.append(art)
            continue
        features = embedder.embed(examples)
        ok.append(art)
        heads.append(prototype(head.project(features)))
        if ensemble is not None:
            ens.append([prototype(z) for z in ensemble.project(features)])
    head_protos = np.stack(heads) if heads else np.zeros((0, head.proxies.shape[1]), np.float32)
    ens_protos = [np.stack(per) for per in zip(*ens)] if ens else None
    return Prototypes(ok, renamed, head_protos, ens_protos), bad


def extend_head(head, protos: Prototypes):
    """Uma cabeça nova com as artes acrescentadas no fim (os índices antigos não mudam)."""
    names = [list(n) + protos.renamed.get(k, []) for k, n in enumerate(head.names)]
    if not protos.arts:
        return replace(head, names=names)
    return replace(
        head,
        proxies=np.vstack([head.proxies, protos.head]).astype(np.float32),
        names=names + [list(a.names) for a in protos.arts],
        kinds=np.concatenate([np.asarray(head.kinds), np.array(["unique"] * len(protos.arts))]),
        sizes=np.vstack([head.sizes, np.array([a.size for a in protos.arts])]),
        icons=list(head.icons) + [a.icon for a in protos.arts],
    )
