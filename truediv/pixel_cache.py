"""Cache por pixels entre capturas: o mesmo recorte devolve o mesmo resultado sem recalcular.

Entre a leitura do Hideout e a volta do mapa (e nas leituras passivas), a maior parte das
células do inventário não muda. Cada resultado que depende só de um recorte fica guardado
pela impressão digital (BLAKE2b de 128 bits) EXATAMENTE dos pixels de que ele depende, então
o resultado é idêntico ao calculado. LRU com número máximo de entradas (memória limitada),
seguro para várias threads.
"""

import threading
from collections import OrderedDict
from hashlib import blake2b

import numpy as np


def pixel_key(*parts) -> bytes:
    """Impressão digital de arrays (formato + bytes) e valores simples, nesta ordem."""
    h = blake2b(digest_size=16)
    for part in parts:
        if isinstance(part, np.ndarray):
            h.update(repr((part.shape, part.dtype.str)).encode())
            h.update(np.ascontiguousarray(part).tobytes())
        else:
            h.update(repr(part).encode())
        h.update(b"|")
    return h.digest()


class PixelLRU:
    def __init__(self, maxsize: int) -> None:
        self.maxsize = maxsize
        self._data: OrderedDict[bytes, object] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = self.misses = 0

    def get(self, key: bytes, default=None):
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                self.hits += 1
                return self._data[key]
            self.misses += 1
            return default

    def put(self, key: bytes, value) -> None:
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        return len(self._data)
