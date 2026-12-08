"""Evidence required by the offline stash reader for catalog identities."""

from collections import defaultdict
from collections.abc import Callable
from hashlib import sha256

import numpy as np

from .level_families import is_uncut_gem, level_of
from .money_reader import WAYSTONE, MoneyReader, _rgba
from .money_variants import TWIN, TwinTieBreaker, VariantResolver, base_name, numeral_of
from .roman import has_shaded_final_bar, read_level
from .vision import InventoryReader


def _identity_stem(name: str) -> str:
    return "Waystone" if WAYSTONE.fullmatch(name) else base_name(name)


class StashIdentity:
    def __init__(self, coins: InventoryReader, money: MoneyReader | None) -> None:
        self.coins = coins
        self.money = money
        catalog = [(item.name, item.icon_path) for item in coins.catalog.items()]
        self.coin_names = {name for name, _ in catalog}
        self.numbered_names = set(VariantResolver(catalog).family)
        self.aliases: set[str] = set()
        self.twins = None
        self.rivals: dict[str, tuple[str, ...]] = {}
        if money is not None:
            arts = [art for art in money.arts if art.money]
            named = [(art.name, art.path) for art in arts]
            catalog.extend(named)
            variants = money.variants or VariantResolver(named)
            self.numbered_names.update(variants.family)
            self.twins = money.twins or TwinTieBreaker(arts)

        names_by_path = defaultdict(set)
        for name, path in catalog:
            names_by_path[path].add(name)
        names_by_art = defaultdict(set)
        for path, names in names_by_path.items():
            image = _rgba(path)
            if image is not None:
                names_by_art[image.shape, sha256(image.tobytes()).digest()].update(names)
        for names in names_by_art.values():
            if len({_identity_stem(name) for name in names}) > 1:
                self.aliases.update(names)

    def confirms(self, name: str, cell: np.ndarray, region: Callable[[], np.ndarray]) -> bool:
        if name in self.aliases:
            return False
        waystone = WAYSTONE.fullmatch(name)
        level = int(waystone.group(1)) if waystone else level_of(name)
        if level is None and name not in self.numbered_names and not is_uncut_gem(name):
            return self._art_confirms(name, cell, region)
        if level is None:
            level = numeral_of(name)
        # A shared-art base grade can also be the result of an unreadable higher grade.
        return (level is not None and read_level(cell, dimmed=True, strict=True, intact=True) == level
                and not has_shaded_final_bar(cell, level, level + 1))

    def _art_confirms(self, name: str, cell: np.ndarray, region: Callable[[], np.ndarray]) -> bool:
        if self.money is None:
            return name not in self.coin_names or self._catalog_art_confirms(name, cell)
        twins = self.twins
        if twins is None or name not in twins.by_name:
            return True
        if name not in self.rivals:
            similarity = (twins.thumbs @ twins.thumbs[twins.by_name[name]].T).max(axis=1)
            self.rivals[name] = tuple(sorted({twins.arts[i].name for i in np.flatnonzero(similarity >= TWIN)} - {name}))
        rivals = self.rivals[name]
        if not rivals:
            return True
        padded = region()
        # Start from the rival, which stays selected if the emblem cannot break the tie.
        return all(
            not self.money._main_tie(padded, name, rival)
            or twins.resolve(self.money.by_name[rival], padded, self.money.size).name == name
            for rival in rivals
        )

    def _catalog_art_confirms(self, name: str, cell: np.ndarray) -> bool:
        match, _, ranked = self.coins._match_ranked(cell, linear=True)
        if not ranked:
            return match is not None and match.name == name
        templates = self.coins._tmpl_items
        own = [i for i in ranked if templates[i].name == name]
        rivals = [i for i in ranked if templates[i].name != name]
        return any(
            all(self.coins._twins.supports(cell, rival, i, self.coins.config.min_confidence) for rival in rivals)
            for i in own
        )
