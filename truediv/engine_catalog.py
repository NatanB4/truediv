"""Parte do `Engine` que abre o catálogo de itens. Sem ele, o motor sobe degradado e avisa (M1 do QA do motor).

Antes, um `catalog.json` ausente ou corrompido impedia o motor de subir, e a causa não aparecia em lugar nenhum.
Agora ele sobe com um catálogo vazio: o tempo, as mortes e os mapas seguem contando, e **nenhuma leitura conta**
(todas ficam parciais): sem os ícones, uma bolsa cheia seria lida como vazia e viraria base ou loot zero.

O arquivo que não se lê como catálogo é posto de lado (renomeado, com a data), nunca apagado: na abertura seguinte a
semente do pacote ou do repositório o refaz. Um arquivo que só não abriu agora (permissão, antivírus) fica onde está.
"""

from datetime import datetime
from enum import StrEnum
import os
from pathlib import Path

from truediv.catalog import LocalCatalog
from truediv.contracts import CatalogItem, PriceSnapshot
from truediv.engine_guard import stack

_set_aside: set[Path] = set()  # postos de lado neste processo: outra tentativa de subir diz o mesmo motivo
CATALOG_OFF = "catálogo de itens fora do ar"  # motivo de leitura parcial
_TAIL = ("O tempo e as mortes dos mapas seguem contando, sem loot nem preço. Feche e abra o TrueDiv; se continuar, "
         "reinstale (seus mapas ficam guardados).")


class CatalogProblem(StrEnum):
    MISSING = "missing"
    BROKEN = "broken"
    UNAVAILABLE = "unavailable"


MESSAGES = {
    CatalogProblem.MISSING: f"O catálogo de itens não foi encontrado. {_TAIL}",
    CatalogProblem.BROKEN: f"O catálogo de itens está corrompido e foi posto de lado. {_TAIL}",
    CatalogProblem.UNAVAILABLE: f"O catálogo de itens não abriu agora (permissão, disco ou antivírus). {_TAIL}",
}


class EmptyCatalog:
    """Catálogo sem itens, com o mesmo contrato do `LocalCatalog`. A taxa 0 já é a de uma liga sem cotação."""

    def items(self) -> list[CatalogItem]:
        return []

    def get(self, item_id: str) -> CatalogItem | None:
        return None

    def snapshot(self) -> PriceSnapshot:
        return PriceSnapshot("", "", 0.0, "")

    def stored_snapshot(self) -> PriceSnapshot:
        return self.snapshot()

    def price_at(self, item_id: str) -> str | None:
        return None

    def last_quote(self, item_id: str) -> tuple[float | None, str | None]:
        return None, None

    def last_value(self, item_id: str) -> float | None:
        return None


def set_aside(path: Path, now: datetime | None = None) -> Path | None:
    """`catalog.json` → `catalog-broken-<data>.json`, sem apagar nem sobrescrever nada. `None` se não deu."""
    now = now or datetime.now()
    target = path.with_name(f"{path.stem}-broken-{now:%Y%m%d-%H%M%S-%f}{path.suffix}")
    try:
        if target.exists():
            return None
        os.rename(path, target)
    except OSError:
        return None
    return target


def open_local(engine, cache: Path) -> LocalCatalog | EmptyCatalog:
    """O catálogo em cache ou, se ele não abre, um vazio: o motivo fica em `engine.catalog_problem`, com a pilha no log."""
    path = cache / "catalog.json"
    try:
        catalog = LocalCatalog(cache)
        if catalog.items():
            return catalog
        error: Exception = ValueError("catálogo sem itens")
    except Exception as problem:  # noqa: BLE001 - JSON cortado, chave faltando, tipo errado: a pilha vai para o log
        error = problem
    if isinstance(error, FileNotFoundError):
        kind = CatalogProblem.BROKEN if path in _set_aside else CatalogProblem.MISSING
    elif isinstance(error, (OSError, MemoryError, RecursionError)):  # não é o arquivo: ele fica onde está
        kind = CatalogProblem.UNAVAILABLE
    else:
        kind = CatalogProblem.BROKEN
    aside = set_aside(path) if kind is CatalogProblem.BROKEN and path.exists() else None
    if aside:
        _set_aside.add(path)
    engine.catalog_problem = kind
    kept = f", guardado como {aside.name}" if aside else ""
    engine.log(f"Catálogo de itens fora do ar ({kind.value}): {type(error).__name__}{kept}.\n{stack(error)}", show=False)
    return EmptyCatalog()


class CatalogMixin:
    """Usa `log` do `Engine`."""

    catalog_problem: CatalogProblem | None = None

    def _warn_catalog(self) -> None:
        """Aviso ao jogador, quando o laço do motor começa (depois das mensagens da partida)."""
        if self.catalog_problem is not None:
            self.log(MESSAGES[self.catalog_problem])

    def _catalog_state(self) -> dict:
        problem = self.catalog_problem
        return {"ok": problem is None, "problem": problem.value if problem else None,
                "message": MESSAGES[problem] if problem else None}
