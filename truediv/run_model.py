"""Os dados de uma run (um mapa) e da leitura que fechou uma entrada; o RunTracker (runs.py) os monta.

Separado de runs.py, que reexporta `Run` e `ReturnRead` (importe de lá ou daqui)."""

from dataclasses import dataclass, field
from datetime import datetime

from truediv.consumption_review import QuantityReview
from truediv.costs import RunCost
from truediv.loot_diff import counted, merge, value_of
from truediv.quotes import Inventory


@dataclass
class Run:
    number: int
    area: str
    seed: int
    started_at: datetime
    ended_at: datetime | None = None
    entries: int = 1
    deaths: int = 0
    map_seconds: float = 0.0
    loot: Inventory = field(default_factory=dict)
    # Entradas cuja grade de base ou de volta faltou: o lucro fica incompleto.
    missing_segments: int = 0
    # Custo congelado na entrada (perfil ativo) e o que sumiu do inventário.
    cost: RunCost | None = None
    consumed: Inventory = field(default_factory=dict)
    # Números (1, 2, ...) das entradas cuja base não veio de uma leitura no
    # Hideout feita depois da volta anterior.
    stale_baseline_entries: list[int] = field(default_factory=list)
    # Tempo parado no Hideout enquanto esta run estava aberta (entre reentradas
    # e até o próximo mapa): a pausa do Hideout desconta isto do tempo real.
    hideout_seconds: float = 0.0
    # Itens que o jogador marcou como "não foi drop" (troca, compra, baú): continuam
    # gravados em `loot`, mas não contam, nem o que vier deles em leituras futuras.
    excluded: list[str] = field(default_factory=list)
    # Nível da área do mapa (do "Generating level N"); None nas runs gravadas antes dele.
    area_level: int | None = None
    # Telas de loading dentro da janela da run (até o próximo mapa), com a duração do log.
    # None = run gravada antes da medida (não é zero).
    loading_seconds: float | None = 0.0
    # Parte do loading que veio logo depois de uma morte no mapa (proxy do tempo perdido).
    death_seconds: float | None = 0.0
    # Liga em uso quando o mapa começou e se o jogador a tinha escolhido ou confirmado.
    # None = run gravada antes do registro da liga ("não registrada").
    league: str | None = None
    league_confirmed: bool = False
    # Algum campo secundário ilegível no banco, lido neutro (truediv/run_check.py): o selo é no mínimo "~".
    damaged: bool = False
    # Mapa encontrado pela correção de um registro antigo, sem uma entrada em andamento.
    historical_open: bool = field(default=False, repr=False, compare=False)
    consumption_pending: bool = False  # uma diferença de quantidade do consumo ficou fora da conta
    consumption_reviews: dict[int, tuple[QuantityReview, ...]] = field(default_factory=dict, repr=False, compare=False)

    @property
    def counted_loot(self) -> Inventory:
        return counted(self.loot, self.excluded)

    @property
    def loot_divine(self) -> float:
        return value_of(self.counted_loot)

    @property
    def cost_divine(self) -> float:
        return self.cost.total if self.cost else 0.0

    @property
    def profit_divine(self) -> float:
        return self.loot_divine - self.cost_divine

    def add_loot(self, extra: Inventory) -> None:
        self.loot = merge(self.loot, extra)


@dataclass(frozen=True)
class ReturnRead:
    """A leitura que fechou uma entrada no mapa: com qual base e qual loot (para conferir depois)."""

    run: Run
    entry: int
    base_ref: object | None  # `ref` da leitura usada como base; None se não houve base
    base_fresh: bool
    loot: Inventory
    entered_at: datetime | None  # entrada no mapa: as bases possíveis são leituras de antes dela
    base_at: datetime | None = None  # quando a base usada foi lida
    pending: dict[str, str] = field(default_factory=dict)  # diferença a confirmar, por chave e nome
