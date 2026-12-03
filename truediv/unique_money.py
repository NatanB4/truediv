"""Monetários do UniqueReader: leituras do MoneyReader com cache por pixels, veto de gema, gêmeos de fora do
catálogo e as entradas do inventário (únicos e monetários) com as chaves e categorias de cada um.

Separado de unique_reader.py (que fica com o contorno, a CNN, o NCC e a ordem do caminho do motor) sem mudar
nenhuma conta: os métodos são os mesmos, num mixin que o UniqueReader herda.
"""
from dataclasses import replace
from typing import Callable

import numpy as np

from .contracts import DetectedItem, UNIDENTIFIED_UNIQUE_KEY, UNIDENTIFIED_UNIQUE_NAME, SnapshotResult, UnidentifiedUnique
from .footprint import Piece, Verdict
from .money_reader import GEM_VETO, MONEY_EQUIPMENT_LEAD, MONEY_MIN, Art, MoneyHit, cell_region
from .pixel_cache import pixel_key
from .runs import Inventory, Stack
from .segmenter import Footprint
from .stacking import stacks

PREFIX = "unique:"
CATEGORY = "Únicos"
# Monetários fora do catálogo de moedas do app: tábuas (preço do feed, o menor entre
# as raridades), waystones (sem preço público: aparecem valendo 0) e outros 1x1 do
# RePoE (cotação do poe.ninja pelo nome, quando houver).
MONEY_PREFIXES = {"Tablet": ("tablet:", "Tábuas"), "Waystone": ("waystone:", "Waystones")}
OTHER_MONEY = ("money:", "Outros monetários")
MONEY_CACHE_SIZE = 2048  # leituras monetárias e vetos de gema guardados entre capturas
_MISSING = object()  # a leitura monetária pode ser None (catálogo sem monetário)


def common_gear(piece: Piece, hit: MoneyHit | None) -> bool:
    """Peça sem item de valor que é equipamento comum (não único, sem valor), e não um item de valor que falhou.

    Único em dúvida (faixa ambígua) nunca é comum. Moedas, fragmentos, runas e waystones são 1x1:
    uma peça maior que não é único é equipamento. Numa 1x1, é comum quando uma arte não monetária
    (base de anel, amuleto, joia ou gema) explica o recorte com folga sobre a melhor monetária."""
    if piece.verdict is Verdict.AMBIGUOUS:
        return False
    if piece.footprint.width * piece.footprint.height > 1:
        return True
    if hit is None:
        return False
    return hit.gem >= GEM_VETO or (hit.other >= MONEY_MIN and hit.other >= hit.score + MONEY_EQUIPMENT_LEAD)


def money_key(art: Art) -> str:
    if art.item_id:
        return art.item_id
    prefix = MONEY_PREFIXES.get(art.kind, OTHER_MONEY)[0]
    return prefix + art.name


class MoneyCells:
    """Mixin do UniqueReader: usa self.money, self.twins, self._money_cache, self._money_arts, self.prices,
    self.money_prices, self.currency_value e self.catalog."""

    twins = None  # OutsideTwins (money_twins); sem MoneyReader, nenhum
    liquids = None  # LiquidColor (liquid_color)
    last_recognized_cells: frozenset[tuple[int, int]] = frozenset()
    # Peças que não viraram item de valor na última leitura: (contorno, é equipamento comum?).
    # Equipamento comum (não único, sem valor) não conta como "não reconhecido"; o resto é
    # item de valor que pode ter falhado (deixa a leitura parcial).
    last_other_pieces: tuple[tuple[Footprint, bool], ...] = ()
    last_value_pieces: tuple[Footprint, ...] = ()  # contornos das peças que viraram item de valor
    last_value_items: tuple[tuple[Footprint, str, int], ...] = ()  # (contorno, chave, quantidade)
    last_unidentified: tuple[UnidentifiedUnique, ...] = ()  # únicos sem nome confiável da última leitura
    last_pending_items: tuple[DetectedItem, ...] = ()  # arte lida, nível ou quantidade para conferência
    currency_tie = None

    def _coin_checks(self, grid: np.ndarray, result: SnapshotResult):
        """Veto de gema e leituras do catálogo de moedas trocadas pelo MoneyReader."""
        return self._gem_vetoes(grid, result), self._replaced_reads(grid, result.items)

    def _money_value(self, name: str) -> float | None:
        """Cotação congelada para o desempate do VariantResolver, do catálogo de moedas ou do feed."""
        art = self.money.by_name.get(name) if self.money is not None else None
        if art is None:
            return None
        lookup = self.currency_tie or self.currency_value
        value = lookup(art.item_id) if art.item_id else None
        return self.money_prices.tie(art) if value is None else value

    def _replaced_reads(self, grid: np.ndarray, items) -> dict:
        """Leituras do catálogo que trocam de item: gêmeo de fora confirmado (money_twins) e, nas outras,
        líquido de emoção trocado pela cor (liquid_color). {(linha, coluna): MoneyHit}."""
        out = self.twins.confirm_many(grid, items, self._money_cache) if self.twins is not None else {}
        if self.liquids is not None:
            rest = [i for i in items if (i.row, i.col) not in out]
            out.update(self.liquids.confirm_many(grid, rest, self._money_cache))
        return out

    def _gem_vetoes(self, grid: np.ndarray, result: SnapshotResult) -> set[tuple[int, int]]:
        """Células lidas pelo catálogo de moedas em que uma gema bate claramente melhor."""
        read = [i for i in result.items if i.art_read]
        regions = [cell_region(grid, i.row, i.col) for i in read]
        keys = [pixel_key(region, "gema", i.name) for region, i in zip(regions, read)]
        beats = [self._money_cache.get(key) for key in keys]
        missing = [k for k, value in enumerate(beats) if value is None]
        if missing:  # em lote: mesma resposta que uma célula por vez
            for k, value in zip(missing, self.money.gem_beats_many([regions[k] for k in missing],
                                                                   [read[k].name for k in missing])):
                beats[k] = value
                self._money_cache.put(keys[k], value)
        return {(i.row, i.col) for i, value in zip(read, beats) if value}

    def _money_many(self, grid: np.ndarray, cells: list[Footprint]) -> list[MoneyHit | None]:
        """Leituras monetárias das células, reaproveitando as de pixels já lidos."""
        regions = [cell_region(grid, f.row, f.col) for f in cells]
        keys = [pixel_key(region, "monetário") for region in regions]
        hits = [self._money_cache.get(key, _MISSING) for key in keys]
        missing = [i for i, hit in enumerate(hits) if hit is _MISSING]
        if missing:
            for i, hit in zip(missing, self.money.read_many([regions[i] for i in missing])):
                hits[i] = hit
                self._money_cache.put(keys[i], hit)
        return hits

    def _read_money(self, grid: np.ndarray, cells: list[Footprint], read_quantity=None) -> tuple[dict, dict]:
        """Leituras monetárias das células e, das que são monetárias, a pilha (na resolução original)."""
        hits = dict(zip(cells, self._money_many(grid, cells)))
        quantities = {}
        if read_quantity is not None:
            quantities = {(f.row, f.col): read_quantity(f.row, f.col) for f, hit in hits.items()
                          if self.money.is_money_hit(hit) and stacks(hit.art)}
        return hits, quantities

    def _inventory(self, decided: list[tuple[Piece, bool, MoneyHit | None]],
                   read_quantity: Callable[[int, int], int | None] | None = None) -> Inventory:
        found: Inventory = {}
        recognized: set[tuple[int, int]] = set()
        others: list[tuple[Footprint, bool]] = []
        values: list[Footprint] = []
        items: list[tuple[Footprint, str, int]] = []
        unidentified: list[UnidentifiedUnique] = []
        pending: list[DetectedItem] = []
        for piece, unique, hit in decided:
            f = piece.footprint
            if unique:
                if piece.named:
                    key, value = PREFIX + piece.name, self.prices.value(piece) or 0.0
                else:  # único sem nome confiável: aparece, sem valor, e o jogador diz o que é (contracts.py)
                    key, value = UNIDENTIFIED_UNIQUE_KEY, 0.0
                    unidentified.append(UnidentifiedUnique(f.row, f.col, f.width, f.height,
                                                           piece.suggestions or piece.names, round(piece.score, 3)))
                _add(found, key, value)
                items.append((f, key, 1))
                recognized.update((r, c) for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width))
                values.append(f)
            elif self.money is not None and self.money.is_money_hit(hit):
                # Item sem pilha: o número do canto não multiplica o valor.
                quantity = read_quantity(f.row, f.col) if read_quantity and stacks(hit.art) else 1
                key = money_key(hit.art)
                if hit.level_pending or quantity is None:
                    pending.append(DetectedItem(
                        f.row, f.col, None, hit.art.name, quantity, hit.score, None, None, None,
                        pending_item_id=None if hit.level_pending else key,
                    ))
                    continue
                self._money_arts[key] = hit.art
                value = self.currency_value(key) if hit.art.item_id else None
                _add(found, key, self.money_prices.value(hit.art) if value is None else value, quantity)
                items.append((f, key, quantity))
                recognized.update((r, c) for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width))
                values.append(f)
            else:
                others.append((f, common_gear(piece, hit)))
        self.last_recognized_cells = frozenset(recognized)
        self.last_other_pieces = tuple(others)
        self.last_value_pieces = tuple(values)
        self.last_value_items = tuple(items)
        self.last_unidentified = tuple(unidentified)
        self.last_pending_items = tuple(pending)
        return found

    def label_items(self) -> list[tuple[str, str, str, str | None, float | None, bool]]:
        """Itens que só este leitor conhece (únicos e monetários fora do catálogo de moedas), para a
        conferência rotular um item lido errado: (chave, nome, categoria, ícone URI ou None, valor em div ou
        None sem cotação, empilha?)."""
        rows: dict[str, tuple[str, str, str, str | None, float | None, bool]] = {}
        unique_prices = self.prices.by_name
        for item in list(self.catalog.items.values()):
            if not item.name.strip():
                continue
            key = PREFIX + item.name
            if key not in rows:
                icon = self.catalog.icon_path(item)
                rows[key] = (key, item.name, CATEGORY, icon.resolve().as_uri() if icon.exists() else None,
                             unique_prices.get(item.name), False)
        for art in self._label_arts():
            key = money_key(art)
            if key not in rows:
                quote = self.money_prices.quote(art) if art.kind == "Waystone" else self.money_prices.value(art) or None
                rows[key] = (key, art.name, MONEY_PREFIXES.get(art.kind, OTHER_MONEY)[1],
                             art.path.resolve().as_uri() if art.path.exists() else None,
                             quote, stacks(art))
        return list(rows.values())

    def label_item(self, key: str) -> tuple[str, float, bool] | None:
        """Nome, valor (0 sem cotação) e se empilha, de uma chave de `label_items`; None se este leitor não
        conhece a chave. Um monetário rotulado passa a ter nome e ícone no `describe`, como se tivesse sido lido."""
        if key.startswith(PREFIX):
            name = key.removeprefix(PREFIX)
            if name.strip() and any(item.name == name for item in list(self.catalog.items.values())):
                return name, self.prices.by_name.get(name, 0.0), False
            return None
        art = self._arts_by_key().get(key)
        if art is None:
            return None
        self._money_arts[key] = art
        return art.name, self.money_prices.value(art), stacks(art)

    def _arts_by_key(self) -> dict[str, Art]:
        """Chave → arte dos monetários de `_label_arts`, montado uma vez (a lista do MoneyReader não muda)."""
        index = getattr(self, "_label_index", None)
        if index is None:
            index = self._label_index = {}
            for art in self._label_arts():
                index.setdefault(money_key(art), art)
        return index

    def _label_arts(self) -> list[Art]:
        """Artes monetárias fora do catálogo de moedas do app (as de dentro se rotulam pelo catálogo)."""
        arts = self.money.arts if self.money is not None else []
        return [a for a in arts if a.money and a.name.strip() and not (a.item_id and ":" not in a.item_id)]

    def describe(self, key: str) -> tuple[str, str, str | None] | None:
        """Nome, categoria e ícone (URI) de uma chave deste leitor; None se for do catálogo de moedas."""
        if key == UNIDENTIFIED_UNIQUE_KEY:
            return UNIDENTIFIED_UNIQUE_NAME, CATEGORY, None
        if key.startswith(PREFIX):
            name = key.removeprefix(PREFIX)
            item = next((i for i in list(self.catalog.items.values()) if i.name == name), None)
            icon = self.catalog.icon_path(item) if item else None
            return name, CATEGORY, icon.resolve().as_uri() if icon and icon.exists() else None
        # Lida nesta execução ou, depois de reabrir o app, pela chave (rótulo da conferência, histórico).
        art = self._money_arts.get(key) or self._arts_by_key().get(key)
        if art is None or (art.item_id and ":" not in art.item_id):
            return None  # moeda do catálogo do app: nome e ícone vêm de lá
        category = MONEY_PREFIXES.get(art.kind, OTHER_MONEY)[1]
        return art.name, category, art.path.resolve().as_uri() if art.path.exists() else None


def _merged(a: SnapshotResult, b: SnapshotResult) -> SnapshotResult:
    """Duas leituras do leitor de moedas em posições diferentes, somadas."""
    return replace(a, items=list(a.items) + list(b.items), empty_cells=a.empty_cells + b.empty_cells,
                   unrecognized_cells=a.unrecognized_cells + b.unrecognized_cells,
                   total_divine=a.total_divine + b.total_divine, total_exalted=a.total_exalted + b.total_exalted)


def _without(result: SnapshotResult, cells: set[tuple[int, int]]) -> SnapshotResult:
    """O resultado do leitor de moedas sem as leituras das células dadas (viram não reconhecidas)."""
    items, gone = [], []
    for item in result.items:
        if (item.row, item.col) not in cells or not item.art_read:
            items.append(item)
        elif item.item_id:
            gone.append(item)
            items.append(replace(item, item_id=None, name=None, value_divine_unit=0.0,
                                 value_divine_total=0.0, value_exalted_total=0.0))
        else:
            items.append(replace(item, name=None))
    return replace(result, items=items, unrecognized_cells=result.unrecognized_cells + len(gone),
                   total_divine=result.total_divine - sum(i.value_divine_total for i in gone),
                   total_exalted=result.total_exalted - sum(i.value_exalted_total for i in gone))


def _add(found: Inventory, key: str, value: float, quantity: int = 1) -> None:
    """Soma um item; dois iguais ficam com o menor preço."""
    if key in found:
        found[key] = Stack(found[key].quantity + quantity, min(value, found[key].value_divine_unit))
    else:
        found[key] = Stack(quantity, value)
