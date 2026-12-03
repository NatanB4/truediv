"""Parte do `Engine` que lê uma grade: leitor de moedas e de únicos, selo da leitura e as células
que ficam fora do aviso de não reconhecidos. Separada de engine_capture.py (captura e passiva)."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import time
import traceback

import numpy as np

from truediv.base_catalog import BaseCatalog
from truediv.contracts import GridRect, SnapshotResult
from truediv.engine_catalog import CATALOG_OFF
from truediv.money_reader import MoneyReader, money_arts
from truediv.read_quality import Assessment, Quality, assess
from truediv.runs import Inventory
from truediv.segmenter import COLS, ROWS
from truediv.unique_catalog import UniqueCatalog
from truediv.unique_reader import UniqueReader
from truediv.vision import _grid_edges

UNIQUE_READER_OFF = ("Leitor de únicos desligado: o modelo não abriu. Únicos, tábuas, waystones, gemas e "
                     "chaves não estão sendo lidos; as moedas do catálogo continuam. "
                     "Reabra o TrueDiv e, se o problema persistir, reinstale.")
UNIQUE_READ_FAILED = "leitor de únicos falhou"
GRID_READ_FAILED = "leitura da grade falhou"
CELL_READ_FAILED = "células com erro de leitura"
CLOSE_SECONDS = 5.0  # espera por cada thread do leitor de únicos ao fechar
ALL_CELLS = frozenset((r, c) for r in range(ROWS) for c in range(COLS))


def error_stack(error: BaseException) -> str:
    return "".join(traceback.format_exception(type(error), error, error.__traceback__)).rstrip()


class ReadingMixin:
    """Usa `reader`, `unique_reader`, `catalog`, `extra_arts`, `gems`, `payloads` e `log` do `Engine`."""

    unique_reader: UniqueReader | None = None
    unique_reader_error: str | None = None  # tipo do erro que desligou o leitor de únicos (None: ligado ou sem modelo)
    _read_trouble: tuple[str, ...] = ()  # motivos da última leitura que a deixam parcial (erros, não falta de leitura)

    def _unique_reader(self, uniques: UniqueCatalog | None, models: Path | None, prices: dict | None, cache: Path):
        if uniques is None or models is None:
            return None
        try:
            # monetários extras (tábuas, waystones): só células que o leitor de moedas não reconheceu
            extras = (self.extra_arts.arts() if self.extra_arts else []) + (self.gems.arts() if self.gems else [])
            money = MoneyReader(money_arts(self.catalog.items(), BaseCatalog(cache), uniques, extras))

            def currency_value(key: str) -> float | None:
                item = self.catalog.get(key)
                return item.value_divine if item else None

            def extra_names() -> dict[str, str]:
                return {i.id: i.name for i in list(self.extra_arts.items.values())} if self.extra_arts else {}

            reader = UniqueReader(models, uniques, cache, money, currency_value, extra_names)
            reader.price_moment = getattr(self.catalog, "moment", None)
            reader.currency_tie = getattr(self.catalog, "tie_price", None)
        except Exception as error:  # noqa: BLE001 - modelo que não abre: InvalidProtobuf, BadZipFile, EOFError, ValueError...
            # Arquivo faltando, truncado ou zerado (cópia interrompida, disco, antivírus; F2 da auditoria de 28/11):
            # só o leitor de únicos (e o monetário, que vai junto) desliga, com o tipo e a pilha no log, e o jogador
            # é avisado quando o motor começa. Qualquer tipo segue o mesmo caminho: um .npz zerado dá ValueError e
            # um JSON truncado dá JSONDecodeError, que antes desligavam o leitor em silêncio.
            self.unique_reader_error = type(error).__name__
            self.log(f"Reconhecimento de únicos desligado: {type(error).__name__}.\n{error_stack(error)}", show=False)
            return None
        if prices:
            reader.update_prices(prices)
        self.payloads.describe = reader.describe
        self.payloads.label_items = reader.label_items
        return reader

    def _close_reader(self) -> None:
        """Encerra as threads do leitor de únicos: sem isto elas (e os modelos) ficam até o fim do processo."""
        reader = self.unique_reader
        if reader is not None:
            reader.stop.set()
            reader._pool.shutdown(wait=True, cancel_futures=True)
            for thread in (reader.warmed, reader.prototypes):
                thread.join(CLOSE_SECONDS)

    def _warn_reader_off(self) -> None:
        """Aviso ao jogador (canal `log` do motor) de que o leitor de únicos ficou desligado por modelo corrompido.
        Chamado quando o laço do motor começa, depois das mensagens da partida, para não ser sobrescrito."""
        if self.unique_reader_error:
            self.log(UNIQUE_READER_OFF)

    def _extra_price(self, key: str) -> tuple[str, float] | None:
        """Cotação do cache de um tablet ou waystone do catálogo ampliado: (nome, div) ou None. Vencida: 0."""
        found = self.unique_reader.label_item(key) if self.unique_reader else None
        return (found[0], self.book.official(key, found[1])) if found else None

    def _read_grid(self, frame: np.ndarray) -> tuple[SnapshotResult, Inventory, float]:
        """Moedas + únicos + monetários extras de uma grade e o tempo em ms (sem o leitor de únicos,
        ou se ele falhar, o leitor de moedas lê a grade inteira).

        Nunca levanta por erro de leitura: um erro inesperado de célula vira célula não lida (vision), e um do
        leitor de únicos ou da grade inteira vai para o log com o tipo e a pilha. Nesses casos a leitura fica
        parcial (`_assess`): sem os únicos, uma leitura só de moedas completa viraria base, e na volta os
        únicos e monetários virariam loot (R7 da revisão do leitor, 28/11)."""
        started = time.perf_counter()
        height, width = frame.shape[:2]
        rect = GridRect(0, 0, width, height)
        trouble: list[str] = []
        if self.unique_reader:
            try:
                xs, ys = _grid_edges(0, width, rect.cols), _grid_edges(0, height, rect.rows)

                def quantity(row: int, col: int) -> int | None:  # pilha na resolução original da captura
                    return self.reader.read_quantity(frame[ys[row]:ys[row + 1], xs[col]:xs[col + 1]])

                result, extras = self.unique_reader.scan(
                    frame, lambda cells: self.reader.read_positions(frame, rect, cells), quantity)
                self._last_recognized_cells = self.unique_reader.last_recognized_cells
                self._last_others = self.unique_reader.last_other_pieces
                self._last_values = self.unique_reader.last_value_pieces
                self._last_value_items = self.unique_reader.last_value_items
                self._last_unidentified = self.unique_reader.last_unidentified  # contracts.UnidentifiedUnique
                self._read_trouble = self._cell_trouble()
                return result, extras, (time.perf_counter() - started) * 1000
            except Exception as error:  # noqa: BLE001 - erro do leitor de únicos não derruba o motor
                # Tipo e pilha no log em todos os casos: um ValueError ou RuntimeError também pode ser bug de código
                # (o B2 era um ValueError de desempacotamento), e só o tipo não diz onde.
                self._log_unexpected("Leitura de únicos falhou", error)
                trouble.append(UNIQUE_READ_FAILED)
        elif self.unique_reader_error:
            trouble.append(UNIQUE_READ_FAILED)
        self._last_recognized_cells, self._last_others, self._last_values = frozenset(), None, ()
        self._last_value_items = ()
        self._last_unidentified = ()
        try:
            result = self.reader.read(frame, rect)
        except Exception as error:  # noqa: BLE001 - erro fora das células (grade inteira): leitura vazia e parcial
            self._log_unexpected("Leitura da grade falhou", error)
            trouble.append(GRID_READ_FAILED)
            result = SnapshotResult()
        self._read_trouble = tuple(trouble) + self._cell_trouble()
        return result, {}, (time.perf_counter() - started) * 1000

    def _cell_trouble(self) -> tuple[str, ...]:
        """Registra no truediv.log os erros de célula da última leitura (vision.cell_errors); devolve o motivo de
        leitura parcial se houve algum."""
        errors = getattr(self.reader, "cell_errors", None)
        found = False
        while errors:
            found = True
            self._log_once(errors.popleft())
        return (CELL_READ_FAILED,) if found else ()

    def _log_unexpected(self, what: str, error: Exception) -> None:
        self._log_once(f"{what}: {type(error).__name__}.\n{error_stack(error)}")

    def _log_once(self, text: str) -> None:
        """Erro com pilha no truediv.log; a mesma pilha de novo (a passiva relê a cada poucos segundos) vira uma
        linha curta."""
        seen = self.__dict__.setdefault("_logged_stacks", set())
        digest = sha256(text.encode("utf-8", "replace")).hexdigest()
        if digest in seen:
            self.log(f"{text.splitlines()[0]} (mesma pilha de antes)", show=False)
            return
        seen.add(digest)
        self.log(text, show=False)

    def _forget_readings(self) -> None:
        """Apaga o que os leitores guardam por pixels de capturas anteriores. Na troca de liga (e na primeira
        escolha): o membro de uma família de mesma arte foi decidido com os preços da outra economia, ou sem preço
        nenhum, e a mesma célula voltaria com ele."""
        for reader, name in ((self.reader, "_cell_cache"), (self.unique_reader, "_money_cache")):
            cache = getattr(reader, name, None)
            if cache is not None:
                cache.clear()

    def _assess(self, frame: np.ndarray, result: SnapshotResult) -> Assessment:
        """Selo da leitura; as peças incertas que já estavam na leitura anterior não a deixam parcial. Leitura com
        erro (`_read_trouble`) fica parcial, com a grade inteira ilegível: a leitura com o mouse por cima
        (engine_covered) não a completa com as peças da leitura anterior."""
        quality = assess(frame, result, getattr(self, "_last_others", None), getattr(self, "_uncertain_thumbs", ()),
                         getattr(self, "_last_values", ()))
        self._uncertain_thumbs = quality.thumbs
        trouble = getattr(self, "_read_trouble", ())
        if getattr(self, "catalog_problem", None) is not None:
            trouble = (*trouble, CATALOG_OFF)  # sem os ícones, uma bolsa cheia é lida como vazia: nada disso conta
        if trouble:
            reason = " e ".join(([quality.reason] if quality.reason else []) + list(trouble))
            quality = replace(quality, quality=Quality.PARTIAL, reason=reason, unreadable=ALL_CELLS)
        return quality

    def _skip_cells(self) -> frozenset[tuple[int, int]]:
        """Células que não entram no aviso de não reconhecidos: itens de valor e equipamento comum."""
        gear = {(r, c) for f, common in (getattr(self, "_last_others", None) or ()) if common
                for r in range(f.row, f.row + f.height) for c in range(f.col, f.col + f.width)}
        return frozenset(getattr(self, "_last_recognized_cells", frozenset())) | gear
