"""Histórico de runs em SQLite (base para stats por mapa)."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import json
import logging
from pathlib import Path
import sqlite3
from statistics import median

from truediv import db_backup, db_schema, run_check, run_level
from truediv.confidence import Level
from truediv.consumption_review import QuantityReview
from truediv.costs import MAX_QUANTITY, UNIT_CAP, RunCost, stored_profile, unreadable_profile
from truediv.coverage import COUNTED_SQL
from truediv.quotes import dump_inventory, dump_pairs, dump_quotes
from truediv.run_check import IN_PERIOD, LEAGUE, READABLE, START_INSTANT, BadText
from truediv.run_level import LEVEL, RunKey
from truediv.runs import Run, counted

# Filtro de liga das consultas: `ANY_LEAGUE` = todas; None = runs sem liga registrada; texto = aquela liga.
ANY_LEAGUE = object()


def league_filter(league: object) -> tuple[int, str | None]:
    """Parâmetros de `AND (? OR league IS ?)` (o IS do SQLite compara NULL com NULL)."""
    return (1, None) if league is ANY_LEAGUE else (0, league)


# Mapas que a lista da dashboard carrega por vez (os mais recentes). Só a lista tem teto: os números da tela
# (truediv/period_totals.py), o recibo, o CSV e as estatísticas contam todos.
HISTORY_LIMIT = 500

_HISTORY_KEYS = ("started_at", "seed", "area", "ended_at", "entries", "deaths", "map_seconds", "loot_divine",
                 "loot", "missing_segments", "cost", "consumed", "stale_baseline_entries", "excluded", "area_level",
                 "league", "league_confirmed", "quotes",  # `quotes`: procedência crua do loot (truediv/quotes.py)
                 "consumption_pending", "damaged")  # campo ilegível, lido neutro (truediv/run_check.py)
# As colunas de um registro, na ordem de `_HISTORY_KEYS`.
_HISTORY_COLUMNS = """started_at, seed, area, ended_at, entries, deaths, map_seconds,
                      loot_divine, loot_json, missing_segments, cost_json, consumed_json,
                      stale_entries_json, excluded_json, area_level, league, league_confirmed, quotes_json, consumption_pending"""
_HISTORY_NAMES = tuple(name.strip() for name in _HISTORY_COLUMNS.split(","))
_STATS_NAMES = ("started_at", "seed", "area", "ended_at", "map_seconds", "hideout_seconds", "loot_json", "cost_json",
                "excluded_json", "area_level", "deaths", "loading_seconds", "death_seconds")


def history_record(row: tuple) -> dict:
    """Linha de `RunStore.history_rows` → registro com loot, consumo e custo já lidos."""
    record = dict(zip(_HISTORY_KEYS, row))
    record["loot"] = json.loads(record["loot"])
    record["consumed"] = json.loads(record["consumed"] or "{}")
    record["stale_baseline_entries"] = json.loads(record["stale_baseline_entries"] or "[]")
    record["excluded"] = json.loads(record["excluded"] or "[]")
    record["cost"] = RunCost.from_json(record["cost"])  # ilegível: sem custo, com aviso
    record["league_confirmed"] = bool(record.get("league_confirmed"))
    return record


_LOG = logging.getLogger(__name__)
_COST_CEILING = 40 * UNIT_CAP * MAX_QUANTITY  # maior custo que uma estratégia aceita dá: acima disto é estouro


def _repaired_cost(data: bytes) -> str | None:
    """O `cost_json` regravado, ou None se ele já está bom (ou nem é um objeto: a leitura cuida disso). Vem em bytes:
    texto que não é UTF-8 é recusado aqui, e não regravado com os bytes ruins trocados."""
    data = data.decode()
    constants: list[str] = []
    parsed = json.loads(data, parse_constant=lambda name: constants.append(name) or float("nan"))
    if not isinstance(parsed, dict):
        return None
    cost = RunCost.from_dict(parsed)
    fixed = json.dumps(cost.to_dict(), allow_nan=False) if cost else None
    total = parsed.get("total")
    broken = constants or (isinstance(total, (int, float)) and not abs(total) <= _COST_CEILING) or (
        cost is not None and cost.unpriced > sum(1 for line in parsed.get("lines") or []
                                                 if isinstance(line, dict) and line.get("unpriced") is True))
    return fixed if broken else None


class RunStore:
    def __init__(self, path: Path) -> None:
        """Abre o banco e o põe na versão de esquema do app (truediv/db_schema.py), com uma cópia
        `pre_migration` antes se ele tiver dados. Banco de app mais novo: NewerSchemaError."""
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._after_commit: list[Callable[[], None]] | None = None
        self.db = sqlite3.connect(path, factory=run_check.Connection)
        run_check.register(self.db)  # o corte dos períodos e a regra dos mapas que não dá para somar
        run_level.register(self.db)  # o nível do lucro de cada mapa ("firme", "~" ou "?")
        try:
            if db_schema.pending(self.db) and db_schema.has_data(self.db):
                self.backup()  # toda migração mexe no banco do jogador: cópia antes
            db_schema.migrate(self.db)
            self._repair_costs()
        except BaseException:
            self.db.close()
            raise

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Agrupa gravações sem aninhamento e só atualiza os caches após o commit."""
        if self.db.in_transaction:
            raise RuntimeError("Já existe uma transação neste banco.")
        after_commit: list[Callable[[], None]] = []
        self.db.execute("BEGIN IMMEDIATE")
        self._after_commit = after_commit
        try:
            with self.db:
                yield
        finally:
            self._after_commit = None
        for update in after_commit:
            update()

    def commit(self) -> None:
        if self._after_commit is None:
            self.db.commit()

    def after_commit(self, update: Callable[[], None]) -> None:
        if self._after_commit is None:
            update()
        else:
            self._after_commit.append(update)

    def _repair_costs(self) -> None:
        """Custos de mapa gravados com `Infinity`, `NaN`, total fora do teto ou linha fora do teto (banco de
        antes do C2 do QA): a linha inválida passa a "sem cotação" (`CostLine.from_dict`) e o custo é regravado.
        A decisão é pelos valores lidos, não pelo texto (o nome de um item pode ter "NaN"). Só grava o que muda,
        com uma cópia `pre_migration` antes da primeira gravação, e avisa só então: a segunda abertura não
        regrava nada. Custo ilegível fica como está (a leitura dele vira "sem custo", `RunCost.from_json`)."""
        fixes = []
        for started_at, seed, data in self.db.execute(
                "SELECT started_at, seed, CAST(cost_json AS BLOB) FROM runs WHERE cost_json IS NOT NULL").fetchall():
            try:
                fixed = _repaired_cost(data)
            except Exception:  # noqa: BLE001 - linha que nem se lê: pula, com aviso (sem o conteúdo)
                _LOG.warning("Custo de mapa ilegível no banco: pulado na conferência da abertura.")
                continue
            if fixed is not None:
                fixes.append((fixed, started_at, seed))
        if not fixes:
            return
        try:
            self.backup()  # a primeira gravação mexe nos mapas do jogador: cópia antes
        except db_backup.BackupError as error:  # sem cópia não regrava; a leitura já neutraliza (from_json)
            _LOG.warning("Custos de mapa inválidos não regravados: a cópia antes falhou (%s).", type(error).__name__)
            return
        self.db.executemany("UPDATE runs SET cost_json = ? WHERE started_at = ? AND seed = ?", fixes)
        self.db.commit()
        _LOG.warning("%d mapa(s) com custo gravado inválido (infinito ou fora do teto): linhas sem cotação.", len(fixes))

    def _prove_writable(self) -> None:
        """`sqlite3.OperationalError` se outro programa está com o banco (para gravar ou para ler) ou se ele não deixa
        gravar. O `BEGIN EXCLUSIVE` passa num banco somente leitura: só gravar (o mesmo valor, desfeito) prova."""
        if not self.db.in_transaction:
            self.db.execute("BEGIN EXCLUSIVE")
            try:
                self.db.execute(f"PRAGMA user_version = {db_schema.version(self.db)}")
            finally:
                self.db.rollback()

    def backup(self, kind: str = "pre_migration") -> Path:
        """Cópia consistente do banco em `backups/` ao lado dele (truediv/db_backup.py). A de antes de migrar só com o banco
        livre e gravável: sem isso, cada tentativa de abrir deixaria uma cópia, e a rotação apagaria as de antes."""
        if kind == "pre_migration":
            self._prove_writable()
        return db_backup.backup(self.db, db_backup.folder_for(self.path), kind)

    def save(self, run: Run, session_id: int | None = None, *,
             review_image: Callable[[QuantityReview], str] | None = None) -> None:
        """Grava o mapa. A coluna que está ilegível no banco só é regravada se o valor dela mudou no mapa: o neutro
        com que ela foi lida nunca vai por cima do que está lá (truediv/run_check.py)."""
        values = {
            "started_at": run.started_at.isoformat(), "seed": run.seed, "area": run.area,
            "ended_at": run.ended_at.isoformat() if run.ended_at else None,
            "entries": run.entries, "deaths": run.deaths, "map_seconds": run.map_seconds, "loot_divine": run.loot_divine,
            "loot_json": dump_pairs(run.loot), "missing_segments": run.missing_segments,
            "cost_json": json.dumps(run.cost.to_dict()) if run.cost else None, "consumed_json": dump_inventory(run.consumed),
            "consumption_pending": int(run.consumption_pending),
            "stale_entries_json": json.dumps(run.stale_baseline_entries), "hideout_seconds": run.hideout_seconds,
            "session_id": session_id, "excluded_json": json.dumps(run.excluded), "area_level": run.area_level,
            "loading_seconds": run.loading_seconds, "death_seconds": run.death_seconds, "league": run.league,
            "league_confirmed": int(run.league_confirmed), "quotes_json": dump_quotes(run.loot),
        }
        key = (values["started_at"], run.seed)
        kept = {"started_at", "seed", "area", *self.db.check.kept(key, values)}
        # Sessão e nível gravados valem sobre o que vier sem eles; o resto é o do mapa.
        other = {"session_id": "COALESCE(runs.session_id, excluded.session_id)",
                 "area_level": "COALESCE(excluded.area_level, runs.area_level)"}
        changes = ", ".join(f"{name} = {other.get(name, f'excluded.{name}')}" for name in values if name not in kept)
        self.db.execute(
            f"""INSERT INTO runs ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})
            ON CONFLICT (started_at, seed) DO UPDATE SET {changes}""", tuple(values.values()))
        reviews = run.consumption_reviews
        if reviews:
            self.db.executemany(
                """INSERT INTO unknown_cells (read_id, run_started_at, run_seed, entry, row, col, quantity, image,
                                              suggested_id, suggested_name, consumption_review)
                   VALUES (0, ?, ?, ?, -2, ?, 0, ?, ?, ?, ?)
                   ON CONFLICT (run_started_at, run_seed, entry, col) WHERE consumption_review IS NOT NULL DO NOTHING""",
                [(*key, entry, index, review_image(review) if review_image else "", review.key, review.name,
                  review.evidence())
                 for entry, pending in reviews.items() for index, review in enumerate(pending)])
        self.commit()
        if reviews:
            self.after_commit(lambda: setattr(run, "consumption_reviews", {}))
        changed = values.keys() - kept
        self.after_commit(lambda: self.db.check.written(key, changed))

    def history(self, since: str | None = None, limit: int = HISTORY_LIMIT, session_id: int | None = None) -> list[dict]:
        """Runs gravadas, mais recentes primeiro; `since` é ISO 8601 com fuso. Sem sessão: todas."""
        return [history_record(row) for row in self.history_rows(since, limit, session_id)]

    def history_rows(self, since: str | None = None, limit: int = HISTORY_LIMIT,
                     session_id: int | None = None) -> list[tuple]:
        """Linhas de `history` (a própria linha serve de chave de cache). `limit` -1: todas. Sem os mapas que não dá
        para somar, e com os campos ilegíveis dos outros já neutros (truediv/run_check.py)."""
        found = self.db.execute(
            f"""SELECT {_HISTORY_COLUMNS}
               FROM runs WHERE {READABLE} AND {IN_PERIOD} AND (? IS NULL OR session_id = ?)
               ORDER BY {START_INSTANT} DESC, started_at DESC, seed DESC LIMIT ?""",
            (since, since, session_id, session_id, limit),
        ).fetchall()
        return self._clean(found)

    def _clean(self, found: list[tuple]) -> list[tuple]:
        """As linhas de `_HISTORY_COLUMNS` com os campos ilegíveis neutros e, no fim, se havia algum (`damaged`)."""
        damaged = self.db.check.damaged
        return [(*row, row[:2] in damaged) for row in self.db.check.rows(_HISTORY_NAMES, found)]

    def stats_records(self, session_id: int | None = None, league: object = ANY_LEAGUE,
                      current: RunKey | None = None) -> list[dict]:
        """Todas as runs das estatísticas, cada uma com o nível do lucro (`level`): as "?" ficam de fora dos
        números e são contadas (`stats.group_stats`). `current` é o mapa em andamento, que só entra ao fechar;
        outro mapa sem fim é um "?" a contar. Sem sessão: de todas as sessões. `league`: só as daquela liga
        (`league_filter`)."""
        rows = self.db.execute(
            f"""SELECT {', '.join(_STATS_NAMES)}, {LEVEL}
               FROM runs WHERE {READABLE} AND (started_at, seed) IS NOT (?, ?)
                 AND (? IS NULL OR session_id = ?)
                 AND (? OR {LEAGUE} IS ?)
               ORDER BY started_at""", (*(current or (None, None)), session_id, session_id, *league_filter(league))
        ).fetchall()
        return [{
            "started_at": started_at, "area": area, "ended_at": ended_at, "map_seconds": map_seconds,
            "hideout_seconds": hideout_seconds, "loot": counted(json.loads(loot), json.loads(excluded)),
            "cost": RunCost.from_json(cost),
            "area_level": area_level, "deaths": deaths, "loading_seconds": loading, "death_seconds": death,
            "level": Level(level),
        } for (started_at, _, area, ended_at, map_seconds, hideout_seconds, loot, cost, excluded,
               area_level, deaths, loading, death, level) in self.db.check.rows((*_STATS_NAMES, "level"), rows)]

    def league_counts(self, session_id: int | None = None) -> list[tuple[str | None, int, int]]:
        """Por liga dos mapas fechados (None = sem liga registrada), a mais recente primeiro: quantos contam nas
        estatísticas (`COUNTED_SQL`) e quantos são "?" e ficam de fora."""
        return self.db.execute(
            f"""SELECT {LEAGUE} AS name, COUNT(*) FILTER (WHERE {COUNTED_SQL}) AS counted,
                      COUNT(*) - COUNT(*) FILTER (WHERE {COUNTED_SQL})
               FROM runs WHERE {READABLE} AND ended_at IS NOT NULL
                 AND (? IS NULL OR session_id = ?)
               GROUP BY name ORDER BY MAX(started_at) DESC""", (session_id, session_id)).fetchall()

    def set_excluded(self, started_at: str, seed: int, excluded: list[str]) -> bool:
        """Marca os itens "não foi drop" de uma run fora do tracker; o loot gravado fica."""
        found = self.run_loot(started_at, seed)
        if found is None:
            return False
        self.db.execute(
            "UPDATE runs SET excluded_json = ?, loot_divine = ? WHERE started_at = ? AND seed = ?",
            (json.dumps(excluded), run_check.stored_loot_total(found[0], excluded), started_at, seed),
        )
        self.db.commit()
        return True

    def run_record(self, started_at: object, seed: object) -> dict | None:
        """O registro de um mapa pela chave dele, sem teto: um mapa antigo se acha igual a um novo (F15)."""
        if not isinstance(started_at, str) or type(seed) is not int or seed.bit_length() > 63:
            return None  # não é uma chave de mapa (o SQLite só guarda inteiros de 64 bits)
        row = self.db.execute(f"SELECT {_HISTORY_COLUMNS} FROM runs WHERE started_at = ? AND seed = ? AND {READABLE}",
                              (started_at, seed)).fetchone()
        return history_record(self._clean([row])[0]) if row else None

    def run_loot(self, started_at: str, seed: int) -> tuple[dict, list[str]] | None:
        """Loot gravado e itens excluídos de uma run; None se ela não existe (ou não dá para somar)."""
        record = self.run_record(started_at, seed)
        return (record["loot"], record["excluded"]) if record else None

    def set_run_cost(self, started_at: str, seed: int, cost: RunCost) -> bool:
        cursor = self.db.execute(
            "UPDATE runs SET cost_json = ? WHERE started_at = ? AND seed = ?",
            (json.dumps(cost.to_dict()), started_at, seed),
        )
        self.db.commit()
        return cursor.rowcount == 1

    def loot_revelation_reference(self, run: Run) -> float:
        """Loot bruto típico do perfil atribuído ao mapa, só com mapas da mesma liga."""
        cost = run.cost
        if cost is None or cost.profile_id is None:
            return 1.0
        rows = self.db.execute(
            f"""SELECT loot_divine FROM runs
               WHERE {COUNTED_SQL}
                 AND (started_at, seed) != (?, ?)
                 AND (json_extract(CASE WHEN json_valid(cost_json) THEN cost_json END, '$.profile_id') = ?
                      OR (json_extract(CASE WHEN json_valid(cost_json) THEN cost_json END, '$.profile_id') IS NULL
                          AND json_extract(CASE WHEN json_valid(cost_json) THEN cost_json END, '$.profile') = ?
                          AND (SELECT COUNT(*) FROM cost_profiles WHERE name = ?) = 1))
                 AND {LEAGUE} IS ?
               ORDER BY started_at DESC LIMIT 20""",
            (run.started_at.isoformat(), run.seed, cost.profile_id, cost.profile, cost.profile, run.league),
        ).fetchall()
        if len(rows) < 5:
            return 1.0
        return median(row[0] for row in rows) or 1.0

    # Perfis de custo e configurações.
    def profiles(self) -> list[dict]:
        """Estratégias gravadas, com os valores conferidos de novo (`costs.stored_profile`, C2 do QA): um banco
        com preço infinito ou fora do teto não congela a tela. A estratégia que nem é um objeto JSON continua na
        lista (`costs.unreadable_profile`), para o jogador excluir ou recriar."""
        rows = self.db.execute("SELECT id, name, profile_json FROM cost_profiles ORDER BY name").fetchall()
        found = []
        for profile_id, name, data in rows:
            try:  # texto que não é UTF-8 não volta para o editor: salvar gravaria os bytes trocados por cima
                profile = json.loads(data) if not isinstance(data, BadText) else None
            except (ValueError, TypeError, RecursionError):
                profile = None
            if isinstance(profile, dict):
                found.append(stored_profile({**profile, "id": profile_id, "name": str(profile.get("name") or name or "?")}))
            else:
                found.append(unreadable_profile(profile_id, str(name or "")))
        return found

    def save_profile(self, profile: dict, profile_id: int | None = None) -> int:
        data = json.dumps(profile)
        if profile_id is None:
            cursor = self.db.execute("INSERT INTO cost_profiles (name, profile_json) VALUES (?, ?)", (profile["name"], data))
            profile_id = cursor.lastrowid
        else:
            self.db.execute("UPDATE cost_profiles SET name = ?, profile_json = ? WHERE id = ?", (profile["name"], data, profile_id))
        self.db.commit()
        return profile_id

    def delete_profile(self, profile_id: int) -> None:
        self.db.execute("DELETE FROM cost_profiles WHERE id = ?", (profile_id,))
        if self.setting("active_profile") == str(profile_id):
            self.db.execute("DELETE FROM settings WHERE key = 'active_profile'")
        self.db.commit()

    def setting(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if row and isinstance(row[0], BadText):  # ler e regravar (contagem de tablets) trocaria os bytes do original
            raise sqlite3.DataError(f"configuração ilegível: {key}")
        return row[0] if row else None

    def set_setting(self, key: str, value: str | None) -> None:
        if value is None:
            self.db.execute("DELETE FROM settings WHERE key = ?", (key,))
        else:
            self.db.execute("INSERT INTO settings VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))
        self.commit()

    def close(self) -> None:
        self.db.close()
