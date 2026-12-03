"""Mapa gravado com algum campo estragado: uma regra só para a lista, os totais, o recibo, o CSV, as sessões, as
estatísticas e o tracker. A regra e a leitura aceitam o mesmo conjunto: quem lê `runs` filtra por `READABLE` e passa as
linhas por `rows`, que devolve os campos já neutros. Nada é regravado nem apagado por causa disso.

- **Dinheiro, identidade ou tempo do mapa** (loot, cotações, custo, "não foi drop" que mude o loot, início, fim, seed e
  tempo em mapa) que não se lê: o mapa fica fora de tudo que soma ou lista, porque um número desses numa soma vira
  `null` na mensagem, e a tela mostraria 0,00 no lugar do lucro de todos os outros. Quantos são vai em `unreadable`, e
  o lucro do conjunto passa a "?" (`confidence.combine`): falta valor que não dá para estimar.
- **Campo secundário** (gasto, loading, morte, base velha, Hideout, mortes, entradas, entradas sem leitura, nome, nível e
  liga do mapa) que não se lê: fica neutro, o mapa continua no lucro e o selo dele é no mínimo "~" (`damaged`).

Texto que não é UTF-8 não derruba a leitura: o SQLite entrega os textos à regra como bytes, e `BadText` mostra o que dá
para mostrar. O custo tem mais uma rede: linha de custo com valor inválido vira "sem cotação" (`CostLine.from_dict`).
O log ganha uma linha por mapa, uma vez por execução, sem o conteúdo.
"""

from datetime import UTC, datetime, timedelta
from enum import StrEnum
import json
import logging
import math
import sqlite3

_LOG = logging.getLogger(__name__)
CEILING = 1e15  # acima disto é estouro, não valor: um float nem guarda os centavos, e mil mapas continuam somáveis
TIME_CEILING = 1e9  # segundos: nenhum mapa dura 30 anos, e somar isto a uma data não estoura o calendário
COLUMNS = ("started_at", "seed", "ended_at", "map_seconds", "loot_divine", "loot_json", "quotes_json", "cost_json",
           "excluded_json", "area", "area_level", "entries", "deaths", "hideout_seconds", "loading_seconds",
           "death_seconds", "missing_segments", "consumed_json", "stale_entries_json", "league", "league_confirmed",
           "consumption_pending")


def _safe(column: str) -> str:
    """O valor da coluna como uma função do SQLite consegue receber: texto em bytes (texto que não é UTF-8 nem chega a
    uma função Python) e BLOB, que nenhuma coluna de `runs` guarda, como infinito (nunca é um valor bom)."""
    return f"CASE typeof({column}) WHEN 'text' THEN CAST({column} AS BLOB) WHEN 'blob' THEN 9e999 ELSE {column} END"


# Condição de SQL da regra, registrada em cada conexão (`register`). Toda consulta que soma ou lista mapas a usa.
READABLE_ARGS = ", ".join(map(_safe, COLUMNS))
READABLE = f"run_readable({READABLE_ARGS})"
PROBLEM = f"run_problem({READABLE_ARGS})"
LEAGUE = f"run_league({_safe('league')})"  # a liga do mapa nos filtros; ilegível = não registrada
IN_PERIOD = "(? IS NULL OR at_or_after(CAST(started_at AS BLOB), ?))"
START_INSTANT = "run_instant(CAST(started_at AS BLOB))"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MICROSECOND = timedelta(microseconds=1)
# OSError: data sem fuso de antes de 1970 no Windows; RecursionError: JSON aninhado demais.
BROKEN = (ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError, RecursionError)


class BadText(str):
    """Texto do banco que não é UTF-8, com os bytes ruins trocados: serve para mostrar, nunca para gravar de volta."""


def _text(raw: bytes) -> str:
    """Como o SQLite entrega os textos: o que é UTF-8 sai igual ao padrão do Python."""
    try:
        return raw.decode()
    except UnicodeDecodeError:
        return BadText(raw.decode(errors="replace"))


def as_text(value: object) -> str:
    """O que dá para mostrar de um campo de texto estragado (BLOB, bytes que não são UTF-8, número)."""
    return value.decode(errors="replace") if isinstance(value, bytes) else str(value)


def sound(*numbers) -> bool:
    """Todos são números que dá para somar: finitos, até o teto e de verdade (booleano e texto não são)."""
    return all(isinstance(n, (int, float)) and not isinstance(n, bool) and abs(n) <= CEILING for n in numbers)


def sound_unit(unit: object) -> bool:
    """Unidade de preço gravada que dá para somar, inclusive uma cotação de zero."""
    return sound(unit) and unit >= 0


def timed(seconds: object) -> bool:
    """Um tempo que dá para somar, entre si e a uma data."""
    return sound(seconds) and abs(seconds) <= TIME_CEILING


def aware(iso: str) -> datetime:
    """A data gravada, com fuso; sem fuso é a hora local. Texto trocado não é data: no lugar do "T" o Python aceita
    qualquer caractere."""
    at = datetime.fromisoformat(_good(iso))
    return at if at.tzinfo else at.astimezone()


def at_or_after(started_at: bytes | str, since: str) -> bool:
    """O mapa começou no período? Compara os instantes, não os textos: no banco a hora vem com o fuso de quando foi
    gravada. É a função do SQLite que o `RunStore` registra (`IN_PERIOD`), a mesma regra de `stats.period_stats`. Data
    ilegível não é de período nenhum: um mapa estragado não derruba a consulta dos outros."""
    try:
        return aware(started_at.decode() if isinstance(started_at, bytes) else started_at) >= aware(since)
    except BROKEN:
        return False


def _instant(value: bytes | str) -> int | None:
    """Chave cronológica em microssegundos, sem converter o ISO gravado que identifica o mapa."""
    try:
        return (aware(decoded(value)) - _EPOCH) // _MICROSECOND
    except BROKEN:
        return None


def parsed(raw: object, kind: type) -> dict | list:
    """O JSON de uma coluna em que ausente e `null` são a mesma coisa (cotações e custo)."""
    return _read(None if raw == "null" else raw, kind)


def _read(raw: object, kind: type) -> dict | list:
    """O JSON de uma coluna, do tipo esperado (ausente ou vazia: o tipo vazio). Qualquer outra coisa lança."""
    value = json.loads(_good(raw)) if raw else kind()
    if not isinstance(value, kind):
        raise TypeError("JSON de outro tipo")
    return value


def _good(value: object) -> str:
    if not isinstance(value, str) or isinstance(value, BadText):
        raise ValueError("texto ilegível")
    return value


class InvalidPrice(ValueError):
    """Uma quantidade, um preço, ou a soma dos itens está fora da faixa."""


def stored_loot_total(loot: dict, excluded: list[str] | None = None, *, with_lots: bool = False) -> float:
    """Soma dos pares gravados que contam como drop, sem inventar preço para dado inválido."""
    skipped = set(excluded or ())
    values = {}
    for key, pair in loot.items():
        if not isinstance(pair, (tuple, list)):
            raise TypeError("par de loot ilegível")
        quantity, unit = pair[:2] if with_lots else pair
        if not sound(quantity) or not sound_unit(unit):
            raise InvalidPrice
        values[key] = quantity * unit
    total = sum(value for key, value in values.items() if key not in skipped)
    if not sound(sum(values.values())) or not sound(total):
        raise InvalidPrice
    return total


def _cost(raw: object) -> None:
    """O custo se lê? Ausente ou vazio é mapa sem custo; o valor de cada linha é conferido em `CostLine.from_dict`."""
    lines = parsed(raw, dict).get("lines", [])
    if not isinstance(lines, list) or not all(isinstance(line, dict) for line in lines):
        raise TypeError("custo ilegível")


class Problem(StrEnum):
    DATE = "invalid_date"
    NUMBER = "invalid_number"
    DURATION = "negative_duration"
    LOOT = "invalid_loot"
    PRICE = "invalid_price"
    COST_OR_QUOTES = "invalid_cost_or_quotes"
    EXCLUDED = "invalid_exclusions"
    MISMATCH = "loot_mismatch"


def problem(row: dict) -> Problem | None:
    """O que impede de somar o mapa (para o log, sem o conteúdo); None se ele está bom. `row`: as `COLUMNS`."""
    try:
        aware(row["started_at"]).astimezone()
        if row["ended_at"] is not None:
            aware(row["ended_at"]).astimezone()
    except BROKEN:
        return Problem.DATE
    if not (timed(row["map_seconds"]) and sound(row["loot_divine"])) or type(row["seed"]) is not int:
        return Problem.NUMBER
    if row["map_seconds"] < 0:
        return Problem.DURATION
    excluded = _excluded(row["excluded_json"])
    try:
        counted = stored_loot_total(json.loads(_good(row["loot_json"])), excluded)
    except InvalidPrice:
        return Problem.PRICE
    except BROKEN:
        return Problem.LOOT
    try:
        parsed(row["quotes_json"], dict)
        _cost(row["cost_json"])
    except BROKEN:
        return Problem.COST_OR_QUOTES
    if not math.isclose(counted, row["loot_divine"], rel_tol=1e-9, abs_tol=1e-9):
        if excluded is None:
            return Problem.EXCLUDED
        return Problem.MISMATCH
    return None


def _excluded(raw: object) -> list[str] | None:
    """Os itens "não foi drop"; None se não se lê."""
    try:
        found = _read(raw, list) if raw else None
    except BROKEN:
        return None
    return found if found is not None and all(isinstance(key, str) for key in found) else None


def neutral(row: dict) -> dict:
    """Os campos secundários que não se leem, com o valor neutro de cada um (como iria para o banco)."""
    fixes: dict = {}
    for key, value, good in (("entries", 1, sound), ("deaths", 0, sound), ("hideout_seconds", 0.0, timed),
                             ("missing_segments", 1, sound)):
        if not good(row[key]):
            fixes[key] = value  # entradas sem leitura ilegível = 1: o lucro fica parcial ("?"), nunca confirmado
    for key, good in (("loading_seconds", timed), ("death_seconds", timed), ("area_level", sound)):
        if row[key] is not None and not good(row[key]):
            fixes[key] = None  # como nas runs de antes da medida
    if _excluded(row["excluded_json"]) is None:
        fixes["excluded_json"] = "[]"
    for key, kind, check, empty in (("consumed_json", dict, lambda raw: stored_loot_total(raw, with_lots=True), "{}"),
                                    ("stale_entries_json", list, len, "[]")):
        try:
            check(_read(row[key], kind))
        except BROKEN:
            fixes[key] = empty
    if row["league"] is not None and _league(row["league"]) is None:
        fixes |= {"league": None, "league_confirmed": 0}
    elif not sound(row["league_confirmed"]):
        fixes["league_confirmed"] = 0
    if row["consumption_pending"] not in (0, 1):
        fixes["consumption_pending"] = 1
    if not isinstance(row["area"], str) or isinstance(row["area"], BadText):
        fixes["area"] = None  # o nome que dá para mostrar sai do próprio valor (`as_text`)
    return fixes


def drop_row(area: object, loot: str, excluded: object, level: object, *rest) -> tuple:
    """Uma linha da tabela de drops (map_drops.py) com os campos secundários ilegíveis neutros, como nas outras."""
    return (area if isinstance(area, str) else as_text(area), loot, excluded if _excluded(excluded) is not None else "[]",
            level if level is None or sound(level) else None, *rest)


def _league(value: object) -> str | None:
    return value if isinstance(value, str) and not isinstance(value, BadText) else None


def mark_of(columns: tuple) -> tuple:
    """Do que saiu um veredito guardado: os números como são e, de cada texto (bytes), o tamanho e o hash. O hash da
    linha inteira não serve: o de 0 é o de texto vazio, e o de infinito é o de 314159."""
    return tuple((len(value), hash(value)) if isinstance(value, bytes) else value for value in columns)


class RunCheck:
    """A função `run_readable` do SQLite. O veredito de cada mapa fica guardado e só é refeito quando a linha muda:
    as consultas passam por todos os mapas, e conferir é ler os JSON deles."""

    def __init__(self) -> None:
        self._seen: dict[tuple, tuple[tuple, Problem | None]] = {}
        self._warned: set[tuple] = set()
        self.damaged: dict[tuple, dict] = {}  # (início, seed) → campos secundários ilegíveis, com o valor neutro

    def __call__(self, *columns) -> bool:
        return self.reason(*columns) is None

    def reason(self, *columns) -> Problem | None:
        key, mark = (decoded(columns[0]), columns[1]), mark_of(columns)
        found = self._seen.get(key)
        if found is None or found[0] != mark:
            found = self._seen[key] = (mark, self._judge(key, dict(zip(COLUMNS, map(decoded, columns), strict=True))))
        return found[1]

    def _judge(self, key: tuple, row: dict) -> Problem | None:
        reason = problem(row)
        fixes = neutral(row) if reason is None else {}
        self.damaged.pop(key, None)
        if fixes:
            self.damaged[key] = fixes
        if (reason or fixes) and key not in self._warned:
            self._warned.add(key)
            if reason:
                _LOG.warning("Mapa gravado que não dá para somar (%s): fica fora da lista, do lucro, do Div/h e das "
                             "estatísticas. Nada foi regravado.", reason)
            else:
                _LOG.warning("Mapa gravado com campo ilegível (%s): o campo fica neutro, e o mapa segue no lucro, marcado "
                             "como estimado. Nada foi regravado.", ", ".join(fixes))
        return reason

    def rows(self, names: tuple[str, ...], found: list[tuple]) -> list[tuple]:
        """As linhas com os campos estragados neutros. `names`: o nome de cada coluna (com `started_at` e `seed`)."""
        if not self.damaged:
            return found
        start, seed = names.index("started_at"), names.index("seed")
        return [self._fixed(names, row, self.damaged.get((row[start], row[seed]))) for row in found]

    @staticmethod
    def _fixed(names: tuple[str, ...], row: tuple, fixes: dict | None) -> tuple:
        if fixes is None:
            return row
        return tuple(as_text(value) if name == "area" and "area" in fixes else fixes.get(name, value)
                     for name, value in zip(names, row))

    def kept(self, key: tuple, values: dict) -> set[str]:
        """As colunas que uma gravação do mapa não pode tocar: estão estragadas no banco, e o que iria por cima é só o
        valor neutro com que elas foram lidas."""
        fixes = self.damaged.get(key)
        return {name for name, value in values.items() if name in fixes and fixes[name] == value} if fixes else set()

    def written(self, key: tuple, names: set[str]) -> None:
        """As colunas que uma gravação do mapa trocou não estão mais ilegíveis: sem isto, a próxima gravação pularia a
        que voltasse ao valor neutro (até uma consulta conferir a linha de novo)."""
        fixes = {name: value for name, value in self.damaged.pop(key, {}).items() if name not in names}
        if fixes:
            self.damaged[key] = fixes


def decoded(value: object) -> object:
    return _text(value) if isinstance(value, bytes) else value


class Connection(sqlite3.Connection):
    """A conexão do `RunStore`: leva junto a conferência dos mapas (`check`) e o nível do lucro deles (`level`)."""

    check: RunCheck
    level: object  # run_level.StoredLevel


def register(db: Connection) -> None:
    """As funções de SQL dos mapas e a leitura dos textos, na conexão que o `RunStore` abriu."""
    db.text_factory = _text
    db.check = RunCheck()
    db.create_function("at_or_after", 2, at_or_after, deterministic=True)  # o corte dos períodos
    db.create_function("run_instant", 1, _instant, deterministic=True)
    db.create_function("run_readable", len(COLUMNS), db.check, deterministic=True)
    db.create_function("run_problem", len(COLUMNS), db.check.reason, deterministic=True)
    db.create_function("run_league", 1, lambda value: _league(decoded(value)), deterministic=True)


def rows(db: sqlite3.Connection, names: tuple[str, ...], found: list[tuple]) -> list[tuple]:
    """`RunCheck.rows` da conexão (sem ela, banco aberto sem o `RunStore`, as linhas como estão)."""
    check = getattr(db, "check", None)
    return check.rows(names, found) if check is not None else found


def unreadable(db: sqlite3.Connection, session_id: int | None = None,
               since: str | None = None) -> list[tuple[str, int, str]]:
    """(início, seed, área) dos mapas que não dá para somar, de uma sessão (None = todas) e de um período."""
    found = db.execute(
        f"""SELECT started_at, seed, area FROM runs
           WHERE NOT {READABLE} AND (? IS NULL OR session_id = ?) AND {IN_PERIOD}
           ORDER BY started_at""", (session_id, session_id, since, since)).fetchall()
    return [(as_text(started), seed, as_text(area)) for started, seed, area in found]
