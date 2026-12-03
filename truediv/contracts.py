"""Contratos compartilhados entre catalog, vision, log_watcher e stats.

Mudanças aqui passam pelo tech lead: outras partes dependem destes tipos.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol


CRISIS_FRAGMENT_IDS = frozenset({
    "ancient-crisis-fragment",
    "faded-crisis-fragment",
    "weathered-crisis-fragment",
})


@dataclass(frozen=True)
class CatalogItem:
    """Item 1x1 com ícone em cache e cotação."""

    id: str  # id estável da fonte (ex.: "divine")
    name: str  # nome oficial em inglês (ex.: "Divine Orb")
    category: str  # tipo da fonte (ex.: "Currency", "Runes", "Breach")
    icon_path: Path  # PNG local em cache
    value_divine: float  # valor unitário em Divine Orb
    value_exalted: float  # valor unitário em Exalted Orb


@dataclass(frozen=True)
class PriceSnapshot:
    """Metadados da cotação usada (para reproduzir cálculos depois)."""

    league: str
    fetched_at: str  # ISO 8601 em UTC
    exalted_per_divine: float
    source: str  # ex.: "poe.ninja"


class Catalog(Protocol):
    """O que o vision.py precisa do catálogo. Só leitura, sem rede."""

    def items(self) -> list[CatalogItem]: ...

    def get(self, item_id: str) -> CatalogItem | None: ...

    def snapshot(self) -> PriceSnapshot: ...


@dataclass(frozen=True)
class GridRect:
    """Retângulo calibrado do inventário 12x5, em pixels do screenshot."""

    left: int
    top: int
    width: int
    height: int
    cols: int = 12
    rows: int = 5


@dataclass
class DetectedItem:
    row: int
    col: int
    item_id: str | None  # None = célula ocupada sem identificação ou quantidade confirmada
    name: str | None
    quantity: int | None  # None = contador incerto, sem valor até a conferência
    confidence: float  # 0..1, score da correlação normalizada
    value_divine_unit: float | None
    value_divine_total: float | None
    value_exalted_total: float | None
    pending_item_id: str | None = None  # arte identificada, quantidade ainda pendente

    @property
    def art_read(self) -> bool:
        """Arte identificada, incluindo a que ainda depende da leitura da quantidade."""
        return self.item_id is not None or (self.quantity is None and self.name is not None)


WAYSTONE_LEVEL_PENDING = "Waystone, nível a confirmar"


# Único que o leitor reconhece como único mas não sabe nomear (arte fora do catálogo, ou duas artes de nomes
# diferentes quase empatadas). Entra no inventário com esta chave, sem valor; o jogador é quem diz o que é.
UNIDENTIFIED_UNIQUE_KEY = "unique_unidentified"
UNIDENTIFIED_UNIQUE_NAME = "Único a confirmar"


@dataclass(frozen=True)
class UnidentifiedUnique:
    """Uma peça "único não identificado" da última leitura: onde está e o que o leitor sugere.

    A interface mostra o contorno (linha, coluna, largura, altura em células da grade 12x5) e deixa o jogador
    escolher o nome; `candidates` são só sugestões (nomes das artes mais parecidas, da melhor para a pior) e
    podem estar todas erradas. Não tem valor: `value_divine` é sempre None até o jogador identificar."""

    row: int
    col: int
    width: int
    height: int
    candidates: tuple[str, ...]
    confidence: float  # NCC da arte mais parecida (0..1); não é a chance de algum candidato estar certo
    kind: str = UNIDENTIFIED_UNIQUE_KEY
    value_divine: float | None = None


@dataclass
class SnapshotResult:
    items: list[DetectedItem] = field(default_factory=list)
    empty_cells: int = 0
    unrecognized_cells: int = 0
    total_divine: float = 0.0
    total_exalted: float = 0.0
    elapsed_ms: float = 0.0
    # Células cobertas pelas peças lidas (moedas, monetários, únicos e itens grandes), quando o
    # leitor segmenta a grade inteira; None no leitor só de moedas (aí vale `empty_cells`).
    occupied_cells: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)
