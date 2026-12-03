"""Únicos do catálogo sem classe na cabeça (novos depois do treino, ou que chegam com o app
aberto): o UniqueReader calcula o protótipo do próprio ícone em segundo plano (unique_prototypes)
e aplica entre uma captura e outra."""

import logging

from .unique_prototypes import build, pending

PROTOTYPE_CHECK_SECONDS = 60  # de quanto em quanto tempo procura únicos novos no catálogo
_LOG = logging.getLogger(__name__)


class NewArtsWatcher:
    """Mistura do UniqueReader: precisa de art, catalog, embedder, _cache, _arts_lock,
    _prepare_lock, _queued e stop (criados no __init__ do leitor)."""

    _new_arts = None  # protótipos prontos, aplicados no início da próxima captura

    def _watch_catalog(self) -> None:
        self.warmed.join()
        while not self.stop.is_set():
            try:
                self.prepare_new_arts()
            except Exception:  # noqa: BLE001 - a thread não pode morrer; tenta de novo na próxima rodada
                _LOG.warning("Protótipos de únicos novos falharam; nova tentativa em %s s.",
                             PROTOTYPE_CHECK_SECONDS, exc_info=True)
            self.stop.wait(PROTOTYPE_CHECK_SECONDS)

    def prepare_new_arts(self) -> int:
        """Calcula os protótipos das artes do catálogo sem classe; devolve quantas ficaram prontas."""
        with self._prepare_lock:  # uma preparação por vez: a mesma arte nunca entra duas vezes
            return self._prepare_new_arts()

    def ready_new_arts(self) -> None:
        """Prepara e aplica já (ferramentas e testes; no motor a thread faz isso sozinha)."""
        self.prepare_new_arts()
        self._apply_new_arts()

    def _prepare_new_arts(self) -> int:
        if self._new_arts is not None:
            return 0  # o lote anterior ainda não entrou
        head = self.art.head
        arts, renamed = pending(head.icons, head.names, self.catalog, self._cache, self._queued)
        if not arts and not renamed:
            return 0
        protos, bad = build(arts, renamed, head, self.art.ensemble, self.embedder)
        with self._arts_lock:
            self._queued |= {a.icon for a in arts}
            self._new_arts = protos
        if bad:
            _LOG.warning("%d ícones de únicos novos sem transparência: ficam sem protótipo.", len(bad))
        return len(protos.arts)

    def _apply_new_arts(self) -> None:
        if self._new_arts is None:
            return
        with self._arts_lock:
            protos, self._new_arts = self._new_arts, None
        self.art.extend(protos)
