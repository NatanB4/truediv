"""Prototypes for uniques added to the catalog after head training.

The ArcFace head and the ensemble's 3 heads only have classes for training art, so a
new unique (e.g. Thunderstep) would never make the shortlist. Without training anything, compute a
prototype for each new artwork from the icon itself: N lightweight synthetic examples (same as in
`unique_ml.synthesize`: background, scale, shift, brightness, sockets, and JPEG), the same
MobileNetV2 features projected into each head, and a normalized average. Seed is fixed per
artwork, so the same icon always produces the same prototype.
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

N_SYNTH = 24  # Synthetic examples per new artwork.


@dataclass
class NewArt:
    icon: str  # Path relative to the cache folder, as in UniqueHead.icons.
    path: Path
    names: list[str]
    size: tuple[int, int]


def _relative(path: Path, cache: Path) -> str | None:
    """Icon path relative to the cache folder. Try first without resolving links. With a cache subdirectory
    linked elsewhere (a worktree's `data/cache/.cache` junction), `resolve()` moved the icon outside the
    folder, no new art got prototypes, and new uniques disappeared silently (14 artworks, Thunderstep and The
    Fallen Formation in measurement samples, measured in an integration worktree on 2026-11-27)."""
    for icon, root in ((Path(os.path.abspath(path)), Path(os.path.abspath(cache))), (path.resolve(), cache.resolve())):
        try:
            return icon.relative_to(root).as_posix()
        except ValueError:
            continue
    return None


def pending(known_icons: list[str], known_names: list[list[str]], catalog, cache: Path,
            skip: set[str] = frozenset()) -> tuple[list[NewArt], dict[int, list[str]]]:
    """Catalog artworks without a head class (with icon already downloaded), and new names for art
    already known to the head (same icon under a different name)."""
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
            continue  # Icon still pending download. It will be picked up in a later pass.
        art = new.setdefault(icon, NewArt(icon, path, [], (int(item.width), int(item.height))))
        if item.name not in art.names:
            art.names.append(item.name)
    for fix in size_fixes():  # Corrected grid size (unique_catalog_fixes): same artwork in the correct frame.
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
    """Normalized average of examples already projected through a head."""
    mean = projected.mean(axis=0)
    return (mean / (np.linalg.norm(mean) + 1e-8)).astype(np.float32)


@dataclass
class Prototypes:
    """New artworks ready to add: a prototype in the app head and in each ensemble head."""
    arts: list[NewArt]
    renamed: dict[int, list[str]]
    head: np.ndarray  # (new artworks, 256).
    ensemble: list[np.ndarray] | None  # Per head: (new artworks, head dimension).


def build(arts: list[NewArt], renamed: dict[int, list[str]], head, ensemble, embedder) -> tuple[Prototypes, list[NewArt]]:
    """Computes the prototypes and also returns artwork whose icon is unusable (no alpha)."""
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
    """New head with artworks appended at the end, preserving old indices."""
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
