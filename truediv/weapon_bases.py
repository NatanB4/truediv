"""Compare a unique weapon candidate with shipped base art of its class and size."""

from collections import defaultdict

import numpy as np

from .base_catalog import BaseCatalog
from .footprint import RIVAL_GAP, Piece, Verdict
from .unique_catalog import UniqueCatalog
from .unique_match import ArtMatcher, Calibration


class WeaponBases:
    def __init__(self, bases: BaseCatalog, uniques: UniqueCatalog, calibration: Calibration,
                 shape: tuple[int, int]) -> None:
        self.uniques = uniques
        self.classes: dict[str, str] = {}
        self.groups: dict[tuple[str, int, int], list[int]] = defaultdict(list)
        files, sizes = [], []
        indices = {}
        for item in bases.items.values():
            if not item.is_equipment or not item.id.startswith("Metadata/Items/Weapons/"):
                continue
            self.classes[item.name] = item.item_class
            size = item.width, item.height
            if size == (1, 1):
                continue
            path = bases.icon_path(item)
            if not path.is_file():
                continue
            group = self.groups[item.item_class, *size]
            key = path, size
            if key not in indices:
                indices[key] = len(files)
                files.append(path)
                sizes.append(size)
            if indices[key] not in group:
                group.append(indices[key])
        self.matcher = ArtMatcher(files, np.array(sizes), calibration, shape=shape)

    def explains(self, grid: np.ndarray, piece: Piece) -> bool:
        f = piece.footprint
        if piece.verdict is Verdict.NOT_UNIQUE or (f.width, f.height) == (1, 1):
            return False
        # Several catalog entries can share a unique name (e.g. base tier variants).
        # Use the class of any known base type for that name and compare only matching footprints.
        classes = {self.classes[item.base_type] for item in list(self.uniques.items.values())
                   if item.name == piece.name and item.base_type in self.classes}
        candidates = {index for kind in classes for index in self.groups.get((kind, f.width, f.height), ())}
        if not candidates:
            return False
        region = self.matcher.region(grid, f)
        best_base = max(self.matcher.ncc(region, index) for index in candidates)
        return piece.score - best_base < RIVAL_GAP
