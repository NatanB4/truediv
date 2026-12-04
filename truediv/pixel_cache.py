"""Pixel-based cache across captures: the same crop returns the same result without recomputing it.

Between reading in the Hideout and a map return (and in passive readings), most
inventory cells do not change. A result that depends only on a crop is stored
under a fingerprint (128-bit BLAKE2b) of EXACTLY the pixels it depends on, so
it matches the computed result. LRU with a maximum entry count (bounded memory),
safe for multiple threads.
"""

import threading
from collections import OrderedDict
from hashlib import blake2b

import numpy as np


def pixel_key(*parts) -> bytes:
    """Fingerprint of arrays (shape and bytes) and simple values, in that order."""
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
