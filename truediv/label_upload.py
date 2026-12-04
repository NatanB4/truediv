"""Optional labeled crop upload (opt-in): queue with a dedicated thread, timeout, and retries with backoff.

Only raw 64x64 RGB pixels (never an image file) and the label are uploaded. Without consent (`enabled()`
false) or with `TRUEDIV_PRICE_FEED_URL=off` (empty URL), `submit` does nothing."""

import base64
from dataclasses import dataclass
import logging
from queue import Empty, SimpleQueue
from threading import Event, Lock, Thread
from typing import Callable

from .feed_http import ERRORS, post_json
from .label_format import PIXEL_BYTES, SIDE, InvalidLabel, check_label

QUEUED, SENT, FAILED, REJECTED = "queued", "sent", "failed", "rejected"
MAX_ATTEMPTS = 5
BACKOFF_SECONDS = (2.0, 8.0, 30.0, 120.0)  # Between attempts. The server's Retry-After applies if it is longer.
MIN_GAP_SECONDS = 1.0  # Minimum time between uploads. The queue is intentionally slow.
MAX_QUEUE = 500
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class LabelSample:
    label_id: str  # Local idempotency key (sha256 of crop + item_id).
    pixels: bytes  # Raw 64x64 RGB, exactly 12288 bytes (`cell_pixels` converts it).
    item_id: str  # Catalog slug.
    quantity: int  # 0..9999
    catalog_version: str  # Same format as item_id (e.g. "2026-11-25").
    resolution: str  # "1920x1080" and so on, from label_format.RESOLUTIONS.
    source: str  # "passive" or "return".


def cell_pixels(image) -> bytes:
    """Converts a cell crop (HxWx3 array, OpenCV BGR) to the contract's 12288 bytes of 64x64 RGB."""
    import cv2  # Only the client has this. The server does not import this module.

    return cv2.cvtColor(cv2.resize(image, (SIDE, SIDE), interpolation=cv2.INTER_AREA),
                        cv2.COLOR_BGR2RGB).tobytes()


class LabelUploader:
    def __init__(self, base_url: str, install: str, *, enabled: Callable[[], bool] = lambda: False,
                 post: Callable[[str, dict], tuple[int, dict[str, str]]] = post_json,
                 on_change: Callable[[str, str | None], None] | None = None,
                 sleep: Callable[[float], bool] | None = None) -> None:
        off = not base_url or base_url == "off"
        self.url = "" if off else base_url.rstrip("/") + "/labels"
        self.install, self.enabled, self.post, self.on_change = install, enabled, post, on_change
        self.stop = Event()
        self._sleep = sleep or self.stop.wait  # Returns True if a stop was requested.
        self._statuses: dict[str, str] = {}
        self._queue: SimpleQueue[LabelSample] = SimpleQueue()
        self._lock = Lock()
        self._thread: Thread | None = None

    def status(self, label_id: str) -> str | None:
        with self._lock:
            return self._statuses.get(label_id)

    def submit(self, sample: LabelSample) -> None:
        """Nonblocking. Without consent, without a URL, or with a full queue, skips the upload (logs only the reason)."""
        if not self.url or not self.enabled():
            return
        with self._lock:
            if self._statuses.get(sample.label_id) in {QUEUED, SENT, REJECTED}:
                return  # Never duplicates the same label_id.
            if sum(1 for v in self._statuses.values() if v == QUEUED) >= MAX_QUEUE:
                _LOG.warning("Fila de rótulos cheia: recorte ignorado")
                return
        try:
            self._body(sample)
        except InvalidLabel as error:
            self._set(sample.label_id, REJECTED)
            _LOG.info("Rótulo recusado antes do envio | motivo=%s", error)
            return
        self._set(sample.label_id, QUEUED)
        self._queue.put(sample)
        if self._thread is None:
            self._thread = Thread(target=self._run, name="label-upload", daemon=True)
            self._thread.start()

    def close(self) -> None:
        self.stop.set()

    def _body(self, sample: LabelSample) -> dict:
        body = {
            "install_id": self.install, "item_id": sample.item_id, "quantity": sample.quantity,
            "catalog_version": sample.catalog_version, "resolution": sample.resolution, "source": sample.source,
            "pixels_b64": base64.b64encode(sample.pixels).decode() if len(sample.pixels) == PIXEL_BYTES else "",
        }
        check_label({k: v for k, v in body.items() if k != "install_id"})  # Same rule as the server.
        return body

    def _set(self, label_id: str, status: str | None) -> None:
        with self._lock:
            if status is None:
                self._statuses.pop(label_id, None)
            else:
                self._statuses[label_id] = status
        if self.on_change:
            try:
                self.on_change(label_id, status)
            except Exception:  # The UI cannot bring down upload.
                _LOG.exception("on_change do envio de rótulos falhou")

    def _run(self) -> None:
        while not self.stop.is_set():
            try:
                sample = self._queue.get(timeout=0.5)
            except Empty:
                continue
            if not self.enabled():  # Consent withdrawn while crops are queued. Discard them.
                self._set(sample.label_id, None)
                continue
            try:
                status = self._send(sample)
            except Exception:  # noqa: BLE001 - Log the unexpected error with its stack trace (F8) and continue processing the queue.
                _LOG.exception("Envio de rótulo falhou por erro inesperado.")
                status = FAILED
            self._set(sample.label_id, status)
            self._sleep(MIN_GAP_SECONDS)

    def _send(self, sample: LabelSample) -> str:
        body = self._body(sample)
        for attempt in range(MAX_ATTEMPTS):
            wait = BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)]
            try:
                code, headers = self.post(self.url, body)
            except ERRORS as error:
                _LOG.info("Envio de rótulo falhou (%s); tentativa %s", type(error).__name__, attempt + 1)
            else:
                if 200 <= code < 300:
                    return SENT
                if code not in {429, 500, 502, 503, 504}:
                    return REJECTED  # 400/401/404/413...: retries will not help.
                retry = next((v for k, v in headers.items() if k.lower() == "retry-after"), "")
                if retry.isdigit() and int(retry) > 600:
                    return FAILED  # Daily quota exhausted or volume full. Keep the queue moving. The user can try again later.
                if retry.isdigit():
                    wait = max(wait, int(retry))
            if attempt + 1 < MAX_ATTEMPTS and self._sleep(wait):
                break  # A stop was requested.
        return FAILED
