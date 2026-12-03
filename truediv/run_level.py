"""O nível do lucro de cada mapa ("firme", "~" ou "?") fora da lista: nas taxas, nas sessões e nas estatísticas.

A regra é a de `confidence.confidence`, a mesma do selo de cada mapa na tela; aqui ela só recebe os dados de outro
lugar: a linha gravada (função `run_level` do SQLite) ou o mapa do tracker. Decisões do usuário de 30/11/2026:
- G3: falta preço em mais da metade do loot e o lucro vira "?" (a constante e o motivo estão em confidence.py);
- G2: o Div/h deixa de fora só os mapas "?" e diz quantos; o mapa "~" entra, e a taxa sai marcada "~".

Nada é gravado: o nível de um mapa antigo sai do que ele já tem no banco.
"""

from collections.abc import Callable, Mapping
import json

from truediv.confidence import Level, map_confidence
from truediv.costs import RunCost
from truediv.league_open import SETTING_OPEN_SINCE, made_without_league
from truediv.loot_diff import counted
from truediv.quotes import Inventory, attach, fully_recorded
from truediv.run_check import BROKEN, COLUMNS, READABLE_ARGS, BadText, Connection, decoded, mark_of, neutral, problem

RunKey = tuple[str, int]
Cells = Mapping[RunKey, Mapping[str, int]]  # `QualityStore.counts()`: por mapa, quantas células em cada situação
_PENDING, _DISMISSED = "pending", "dismissed"  # os mesmos de quality_store.CellStatus

# Desde quando há mapas sem liga escolhida, como está gravado. Em bytes, como as colunas: texto que não é UTF-8 nem chega
# a uma função Python.
_OPEN_SINCE = f"(SELECT CAST(value AS BLOB) FROM settings WHERE key = '{SETTING_OPEN_SINCE}')"
# O nível de cada linha de `runs`. Mapa sem fim conta como não lido: quem sabe do mapa em andamento é o tracker.
LEVEL = f"run_level({READABLE_ARGS}, {_OPEN_SINCE})"


def level_of(loot: Inventory, excluded: list[str], *, unread: bool, started_at: str, open_since: object, stale: int = 0,
             pending: int = 0, dismissed: int = 0, league: str | None = None, league_confirmed: bool = False,
             cost_unpriced: int = 0, damaged: bool = False, consumption_pending: bool = False) -> Level:
    """`loot`: o gravado inteiro, com os "não foi drop" (`excluded`), que saem do lucro mas ainda provam de quando o mapa é
    (`quotes.fully_recorded`). `unread`: entrada sem leitura, ou mapa que ficou aberto. `started_at` e `open_since`: de
    `league_open.made_without_league`, a mesma regra de `QualityMixin._league_open`."""
    doubt = not league_confirmed if league else made_without_league(league, started_at, open_since, fully_recorded(loot))
    return Level(map_confidence(counted(loot, excluded), missing=int(unread), stale=stale, pending=pending,
                                dismissed=dismissed, league_unconfirmed=doubt, cost_unpriced=cost_unpriced,
                                damaged=damaged, consumption_pending=consumption_pending)["level"])


def _stored(row: dict, pending: int, dismissed: int, open_since: object) -> Level:
    """`row`: as `run_check.COLUMNS`. O mapa que não dá para somar também não tem nível que se sustente."""
    if problem(row) is not None:
        return Level.UNKNOWN
    fixes = neutral(row)  # os mesmos campos neutros com que a lista o lê
    row |= fixes
    cost = RunCost.from_json(row["cost_json"])
    return level_of(attach(json.loads(row["loot_json"]), row["quotes_json"]), json.loads(row["excluded_json"]),
                    unread=row["missing_segments"] > 0 or row["ended_at"] is None,
                    started_at=row["started_at"], open_since=open_since,
                    stale=len(json.loads(row["stale_entries_json"] or "[]")), pending=pending, dismissed=dismissed,
                    league=row["league"], league_confirmed=bool(row["league_confirmed"]),
                    cost_unpriced=cost.unpriced if cost else 0, damaged=bool(fixes),
                    consumption_pending=bool(row["consumption_pending"]))


def _saved(value: object) -> object:
    """A data gravada de `SETTING_OPEN_SINCE`; None se não é texto que se leia."""
    text = decoded(value)
    return None if isinstance(text, BadText) else text


class StoredLevel:
    """A função `run_level` do SQLite. O nível de cada mapa fica guardado e só é refeito quando a linha (ou uma célula
    dele) muda: as consultas passam por todos os mapas. `cells`: as células de cada mapa, as mesmas do selo da lista
    (`QualityStore.counts`, que se liga aqui ao abrir). `open_since`: desde quando há mapas sem liga escolhida, como o
    `LeagueDesk` sabe (ele se liga aqui ao abrir); sem ele, o que está gravado."""

    def __init__(self) -> None:
        self.cells: Callable[[], Cells] = dict
        self.open_since: Callable[[], object] = lambda: None
        self._seen: dict[tuple, tuple[tuple, str]] = {}

    def since(self, saved: object) -> object:
        return self.open_since() or _saved(saved)

    def __call__(self, *given) -> str:
        *columns, saved = given
        key, since = (columns[0], columns[1]), self.since(saved)
        pending, dismissed = _waiting(self.cells(), (decoded(key[0]), key[1]))
        mark = (*mark_of(columns), pending, dismissed, since)
        found = self._seen.get(key)
        if found is None or found[0] != mark:
            try:
                level = _stored(dict(zip(COLUMNS, map(decoded, columns), strict=True)), pending, dismissed, since)
            except BROKEN:
                level = Level.UNKNOWN
            found = self._seen[key] = (mark, level.value)
        return found[1]


def _waiting(cells: Cells, key: RunKey) -> tuple[int, int]:
    """Quantas células do mapa estão à vista e quantas foram descartadas."""
    found = cells.get(key, {})
    return found.get(_PENDING, 0), found.get(_DISMISSED, 0)


def register(db: Connection) -> None:
    db.level = StoredLevel()
    db.create_function("run_level", len(COLUMNS) + 1, db.level)  # não é determinística: as células não são argumento dela


def live_level(db: Connection, run) -> Level:
    """O nível de um mapa que está sendo lido agora, com as células dele no banco."""
    since = db.level.since(db.execute(f"SELECT {_OPEN_SINCE}").fetchone()[0])
    return LiveLevels(db.level.cells, lambda: since).of(run, unread=run.missing_segments > 0)


class LiveLevels:
    """O nível de cada mapa do tracker, refeito só quando algo dele muda (o estado sai a cada segundo)."""

    def __init__(self, cells: Callable[[], Cells] = dict, open_since: Callable[[], object] = lambda: None) -> None:
        self.cells, self.open_since = cells, open_since
        self.read = True  # False: as células não são as do banco agora, e nenhum mapa conta como firme
        self._seen: dict[int, tuple[tuple, Level]] = {}  # número do mapa → (do que ele saiu, nível)

    def of(self, run, unread: bool) -> Level:
        pending, dismissed = _waiting(self.cells(), (run.started_at.isoformat(), run.seed))
        unpriced = run.cost.unpriced if run.cost else 0
        since = self.open_since()
        mark = (tuple(run.loot.items()), tuple(run.excluded), unread, len(run.stale_baseline_entries), run.league,
                run.league_confirmed, unpriced, pending, dismissed, run.damaged, run.consumption_pending, since)
        seen = self._seen.get(run.number)
        if seen is None or seen[0] != mark:
            level = level_of(run.loot, run.excluded, unread=unread, started_at=run.started_at.isoformat(), open_since=since,
                             stale=len(run.stale_baseline_entries), pending=pending, dismissed=dismissed, league=run.league,
                             league_confirmed=run.league_confirmed, cost_unpriced=unpriced, damaged=run.damaged,
                             consumption_pending=run.consumption_pending)
            seen = self._seen[run.number] = (mark, level)
        return Level.APPROX if seen[1] is Level.FIRM and not self.read else seen[1]
