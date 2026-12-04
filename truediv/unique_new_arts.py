"""Catalog uniques without a class in the head (new since training or arriving while the app
is open). UniqueReader computes a prototype from the item's own icon in the background (unique_prototypes)
and applies it between captures."""

import logging

from .unique_prototypes import build, pending

PROTOTYPE_CHECK_SECONDS = 60  # How often to look for new uniques in the catalog.
_LOG = logging.getLogger(__name__)


class NewArtsWatcher:
    """UniqueReader mixin: needs art, catalog, embedder, _cache, _arts_lock,
    _prepare_lock, _queued, and stop (set up in the reader's __init__)."""

    _new_arts = None  # Prepared prototypes, applied at the start of the next capture.

    def _watch_catalog(self) -> None:
        self.warmed.join()
        while not self.stop.is_set():
            try:
                self.prepare_new_arts()
            except Exception:  # noqa: BLE001 - Keep the thread running and retry in the next cycle.
                _LOG.warning("Protótipos de únicos novos falharam; nova tentativa em %s s.",
                             PROTOTYPE_CHECK_SECONDS, exc_info=True)
            self.stop.wait(PROTOTYPE_CHECK_SECONDS)

    def prepare_new_arts(self) -> int:
        """Computes prototypes for catalog art without a class and returns how many are ready."""
        with self._prepare_lock:  # Only one preparation at a time, so the same artwork never enters twice.
            return self._prepare_new_arts()

    def ready_new_arts(self) -> None:
        """Prepares and applies immediately (tools and tests). In the engine the thread does this by itself."""
        self.prepare_new_arts()
        self._apply_new_arts()

    def _prepare_new_arts(self) -> int:
        if self._new_arts is not None:
            return 0  # The previous batch has not been applied yet.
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
