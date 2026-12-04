"""Versão do esquema do banco do TrueDiv (`PRAGMA user_version`) e migrações em ordem.

- Banco novo ou de antes da versão (user_version 0): a migração 1 cria o que falta das
  tabelas e colunas de hoje. Ela é idempotente (só cria o que não existe), então um banco
  já completo de antes da versão só ganha o número.
- Cada migração roda numa transação e grava a versão no fim: tudo ou nada. Antes de
  migrar um banco com dados, quem abre faz uma cópia `pre_migration` (truediv/db_backup.py).
- Banco de uma versão mais nova que a do app: `NewerSchemaError`; o motor não abre (abrir
  e gravar com o esquema velho poderia estragar o que a versão nova gravou).

Para mudar o esquema: acrescente uma função `_vN` em `MIGRATIONS` e suba `SCHEMA_VERSION`.
"""

from datetime import datetime
import sqlite3
from typing import Callable


ACTIVE_SETTING = "active_session"


class NewerSchemaError(Exception):
    """O banco é de uma versão mais nova do app."""


_RUNS = """
CREATE TABLE IF NOT EXISTS runs (
    started_at TEXT NOT NULL,
    seed INTEGER NOT NULL,
    area TEXT NOT NULL,
    ended_at TEXT,
    entries INTEGER NOT NULL,
    deaths INTEGER NOT NULL,
    map_seconds REAL NOT NULL,
    loot_divine REAL NOT NULL,
    loot_json TEXT NOT NULL,
    missing_segments INTEGER NOT NULL,
    PRIMARY KEY (started_at, seed)
)
"""
# Colunas que entraram por ALTER TABLE antes da versão do esquema.
_RUN_COLUMNS = {
    "cost_json": "TEXT",
    "consumed_json": "TEXT NOT NULL DEFAULT '{}'",
    "stale_entries_json": "TEXT NOT NULL DEFAULT '[]'",
    "hideout_seconds": "REAL NOT NULL DEFAULT 0",
    "session_id": "INTEGER",  # sessão do jogador (truediv/sessions.py), ou NULL para mapas ainda sem sessão
    "excluded_json": "TEXT NOT NULL DEFAULT '[]'",  # itens marcados como "não foi drop"
    # Nível da área e tempo de loading (total e logo depois de morrer): NULL nas runs anteriores,
    # para as estatísticas separarem "sem medida" de zero.
    "area_level": "INTEGER",
    "loading_seconds": "REAL",
    "death_seconds": "REAL",
}
_TABLES = [
    """CREATE TABLE IF NOT EXISTS cost_profiles (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, profile_json TEXT NOT NULL)""",
    "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT)""",
    "CREATE INDEX IF NOT EXISTS runs_session ON runs (session_id, started_at)",
]


def _v1(db: sqlite3.Connection) -> None:
    """O esquema de 2026-11-27 (runs com todas as colunas, perfis, ajustes e sessões)."""
    db.execute(_RUNS)
    present = {row[1] for row in db.execute("PRAGMA table_info(runs)")}
    for column, kind in _RUN_COLUMNS.items():
        if column not in present:
            db.execute(f"ALTER TABLE runs ADD COLUMN {column} {kind}")
    for statement in _TABLES:
        db.execute(statement)


# Leituras do inventário e células não reconhecidas (truediv/quality_store.py). Até a v2 elas
# eram criadas pelo QualityStore depois da migração, fora da versão.
_QUALITY = [
    """CREATE TABLE IF NOT EXISTS inventory_reads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    source TEXT NOT NULL,
    session_id INTEGER,
    inventory_json TEXT NOT NULL,
    value_divine REAL NOT NULL,
    run_started_at TEXT,
    run_seed INTEGER,
    entry INTEGER,
    entered_at TEXT,
    base_read_id INTEGER,
    base_kind TEXT,
    loot_json TEXT,
    manual_read_id INTEGER,
    manual_loot_json TEXT
)""",
    """CREATE INDEX IF NOT EXISTS reads_run ON inventory_reads (run_started_at, run_seed)""",
    """CREATE INDEX IF NOT EXISTS reads_at ON inventory_reads (at)""",
    """CREATE TABLE IF NOT EXISTS unknown_cells (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    read_id INTEGER NOT NULL,
    run_started_at TEXT NOT NULL,
    run_seed INTEGER NOT NULL,
    entry INTEGER NOT NULL,
    row INTEGER NOT NULL,
    col INTEGER NOT NULL,
    quantity INTEGER NOT NULL,
    image TEXT NOT NULL,
    grid_height INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    item_id TEXT,
    label_quantity INTEGER,
    label_unit REAL,
    changed_at TEXT
)""",
    """CREATE INDEX IF NOT EXISTS unknown_run ON unknown_cells (run_started_at, run_seed)""",
]


def _v2(db: sqlite3.Connection) -> None:
    """As tabelas do QualityStore (inventory_reads, unknown_cells) e os índices delas, com o mesmo
    SQL de antes: banco que já as tinha só ganha o número; nenhuma linha é criada ou alterada."""
    for statement in _QUALITY:
        db.execute(statement)


def ensure_quality_tables(db: sqlite3.Connection) -> None:
    """Para quem abre o QualityStore numa conexão que não passou pelo `migrate` (demo, testes)."""
    for statement in _QUALITY:
        db.execute(statement)
    _v6(db)
    _v7(db)
    _consumption_cell(db)
    db.commit()


# Caixa de avisos da sessão (truediv/notices.py, W1).
_NOTICES = [
    """CREATE TABLE IF NOT EXISTS notices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL,
    session_id INTEGER,
    at TEXT NOT NULL,
    phase TEXT NOT NULL,
    reason TEXT NOT NULL,
    run_started_at TEXT,
    run_seed INTEGER,
    attempts INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'open'
)""",
    """CREATE INDEX IF NOT EXISTS notices_session ON notices (session_id, status)""",
]


def _v3(db: sqlite3.Connection) -> None:
    """A tabela da caixa de avisos (W1). Só cria; nenhuma outra tabela muda."""
    for statement in _NOTICES:
        db.execute(statement)


def ensure_notice_tables(db: sqlite3.Connection) -> None:
    """Para quem abre o NoticeDesk numa conexão que não passou pelo `migrate` (demo, testes)."""
    for statement in _NOTICES:
        db.execute(statement)
    db.commit()


# Liga e procedência do valor (W7). Só colunas novas: nenhuma linha é reescrita.
_LEAGUE_COLUMNS = {
    "runs": {
        "league": "TEXT",  # liga em uso quando o mapa começou; NULL = não registrada
        "league_confirmed": "INTEGER NOT NULL DEFAULT 0",  # 1 = o jogador tinha escolhido ou confirmado a liga
        "quotes_json": "TEXT",  # procedência por pilha (truediv/quotes.py); NULL = não registrada
    },
    "sessions": {"league": "TEXT"},  # liga em uso quando a sessão começou; NULL = não registrada
}


def _v4(db: sqlite3.Connection) -> None:
    """Liga em cada mapa e sessão e procedência do valor de cada pilha de loot (W7). As linhas de
    antes ficam com NULL ("liga não registrada", "procedência não registrada"): nada é inventado."""
    for table, columns in _LEAGUE_COLUMNS.items():
        present = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
        for column, kind in columns.items():
            if column not in present:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    db.execute("CREATE INDEX IF NOT EXISTS runs_league ON runs (league, started_at)")


# Únicos não identificados (truediv/unique_picks.py): uma linha por peça que entrou no loot de um mapa
# sem nome confiável, com as sugestões do leitor e, depois que o jogador escolhe, o nome e as duas pilhas
# trocadas no loot (para desfazer com a mesma procedência).
_UNIQUE_PICKS = [
    """CREATE TABLE IF NOT EXISTS unique_picks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_started_at TEXT NOT NULL,
    run_seed INTEGER NOT NULL,
    entry INTEGER,
    row INTEGER,
    col INTEGER,
    width INTEGER,
    height INTEGER,
    candidates_json TEXT NOT NULL DEFAULT '[]',
    confidence REAL,
    status TEXT NOT NULL DEFAULT 'pending',
    item_id TEXT,
    stack_json TEXT,
    removed_json TEXT,
    changed_at TEXT
)""",
    """CREATE INDEX IF NOT EXISTS unique_picks_run ON unique_picks (run_started_at, run_seed)""",
]


def _v5(db: sqlite3.Connection) -> None:
    """A tabela dos únicos não identificados e o nome escolhido pelo jogador. Só cria; nada muda nas outras."""
    for statement in _UNIQUE_PICKS:
        db.execute(statement)


def ensure_unique_pick_tables(db: sqlite3.Connection) -> None:
    """Para quem abre o UniquePicks numa conexão que não passou pelo `migrate` (demo, testes)."""
    for statement in _UNIQUE_PICKS:
        db.execute(statement)
    db.commit()


def _v6(db: sqlite3.Connection) -> None:
    """A família detectada e a pilha exata da confirmação, usadas para mostrar o rótulo e desfazer."""
    columns = {row[1] for row in db.execute("PRAGMA table_info(unknown_cells)")}
    if "waystone" not in columns:
        db.execute("ALTER TABLE unknown_cells ADD COLUMN waystone INTEGER NOT NULL DEFAULT 0")
    if "label_stack" not in columns:
        db.execute("ALTER TABLE unknown_cells ADD COLUMN label_stack TEXT")


def _v7(db: sqlite3.Connection) -> None:
    """Identidade da pilha pendente na leitura e na diferença a conferir."""
    reads = {row[1] for row in db.execute("PRAGMA table_info(inventory_reads)")}
    if "pending_quantities" not in reads:
        db.execute("ALTER TABLE inventory_reads ADD COLUMN pending_quantities TEXT")
    cells = {row[1] for row in db.execute("PRAGMA table_info(unknown_cells)")}
    if "suggested_id" not in cells:
        db.execute("ALTER TABLE unknown_cells ADD COLUMN suggested_id TEXT")
    if "suggested_name" not in cells:
        db.execute("ALTER TABLE unknown_cells ADD COLUMN suggested_name TEXT")


def _v8(db: sqlite3.Connection) -> None:
    """Guarda a marca de consumo incompleto junto ao mapa."""
    if "consumption_pending" not in {row[1] for row in db.execute("PRAGMA table_info(runs)")}:
        db.execute("ALTER TABLE runs ADD COLUMN consumption_pending INTEGER NOT NULL DEFAULT 0")


def _consumption_cell(db: sqlite3.Connection) -> None:
    if "consumption_review" not in {row[1] for row in db.execute("PRAGMA table_info(unknown_cells)")}:
        db.execute("ALTER TABLE unknown_cells ADD COLUMN consumption_review TEXT")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS consumption_cell_slot
                  ON unknown_cells (run_started_at, run_seed, entry, col)
                  WHERE consumption_review IS NOT NULL""")


def _v9(db: sqlite3.Connection) -> None:
    """Preserva a marca dos mapas para os quais ainda não se gravava a diferença a conferir."""
    _consumption_cell(db)
    if "consumption_untracked" not in {row[1] for row in db.execute("PRAGMA table_info(runs)")}:
        db.execute("ALTER TABLE runs ADD COLUMN consumption_untracked INTEGER NOT NULL DEFAULT 0")
        db.execute("UPDATE runs SET consumption_untracked = 1 WHERE consumption_pending = 1")


def _v10(db: sqlite3.Connection) -> None:
    """A evidência da v9 não guarda o subtotal lido nem quantas pilhas faltavam."""
    db.execute("""UPDATE runs SET consumption_pending = 1, consumption_untracked = 1
                  WHERE (started_at, seed) IN (
                      SELECT run_started_at, run_seed FROM unknown_cells
                      WHERE consumption_review IS NOT NULL AND
                          CASE WHEN json_valid(consumption_review) THEN json_array_length(consumption_review) ELSE 0 END < 3
                  )""")


def _v11(db: sqlite3.Connection) -> None:
    """Distingue nomes gerados de texto salvo pelo jogador."""
    if "name_kind" in {row[1] for row in db.execute("PRAGMA table_info(sessions)")}:
        return
    db.execute("ALTER TABLE sessions ADD COLUMN name_kind TEXT")
    # A sessão "Anterior" vinha primeiro na migração antiga e herdava as duas datas dos mapas.
    # Cópias antigas podem ter só as chaves dos mapas: sem as datas, o nome fica literal.
    run_columns = {row[1] for row in db.execute("PRAGMA table_info(runs)")}
    if {"session_id", "started_at", "ended_at"} <= run_columns:
        db.execute("""UPDATE sessions AS s SET name_kind = 'previous'
                      WHERE s.id = (SELECT MIN(oldest.id) FROM sessions AS oldest) AND s.name = 'Anterior'
                        AND s.league IS NULL AND s.ended_at IS NOT NULL
                        AND (s.started_at, s.ended_at) = (
                            SELECT MIN(r.started_at), COALESCE(MAX(r.ended_at), MAX(r.started_at))
                            FROM runs AS r WHERE r.session_id = s.id)""")
    # Só o nome que coincide com o minuto gravado tem a assinatura do padrão antigo.
    # O esquema 10 não distinguia um nome digitado que coincidisse exatamente.
    rows = db.execute("SELECT s.id, s.name, s.started_at FROM sessions AS s WHERE s.name_kind IS NULL").fetchall()
    for session_id, name, started_at in rows:
        try:
            started = datetime.fromisoformat(started_at)
        except (TypeError, ValueError):
            continue
        if started.tzinfo is not None and name == f"{started:%d/%m %H:%M}":
            db.execute("UPDATE sessions AS s SET name_kind = 'date' WHERE s.id = ?", (session_id,))


MIGRATIONS: list[Callable[[sqlite3.Connection], None]] = [_v1, _v2, _v3, _v4, _v5, _v6, _v7, _v8, _v9, _v10, _v11]
SCHEMA_VERSION = len(MIGRATIONS)


def version(db: sqlite3.Connection) -> int:
    return int(db.execute("PRAGMA user_version").fetchone()[0])


def pending(db: sqlite3.Connection) -> int:
    """Quantas migrações faltam; NewerSchemaError se o banco é de um app mais novo."""
    current = version(db)
    if current > SCHEMA_VERSION:
        raise NewerSchemaError(f"banco no esquema {current}; este app conhece até o {SCHEMA_VERSION}")
    return SCHEMA_VERSION - current


def has_data(db: sqlite3.Connection) -> bool:
    """Alguma tabela do usuário com linhas (runs, sessões, leituras, ajustes...)."""
    tables = [row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    return any(db.execute(f'SELECT 1 FROM "{name}" LIMIT 1').fetchone() for name in tables)


def migrate(db: sqlite3.Connection, migrations: list | None = None) -> int:
    """Roda as migrações que faltam, em ordem, cada uma numa transação; devolve quantas rodou."""
    steps = MIGRATIONS if migrations is None else migrations
    current = version(db)
    if current > len(steps):
        raise NewerSchemaError(f"banco no esquema {current}; este app conhece até o {len(steps)}")
    for number in range(current + 1, len(steps) + 1):
        db.commit()  # nada pendente de antes entra na transação da migração
        try:
            db.execute("BEGIN IMMEDIATE")
            steps[number - 1](db)
            db.execute(f"PRAGMA user_version = {number}")
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:  # BEGIN que falhou (banco travado) não abriu transação
                db.execute("ROLLBACK")
            raise
    return len(steps) - current
