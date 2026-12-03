import threading

import numpy as np

from truediv.pixel_cache import PixelLRU, pixel_key


def test_key_changes_with_any_pixel_shape_or_extra_value():
    a = np.zeros((4, 4, 3), np.uint8)
    b = a.copy()
    b[3, 3, 2] = 1
    assert pixel_key(a) == pixel_key(a.copy())
    assert pixel_key(a) != pixel_key(b)
    assert pixel_key(a) != pixel_key(a.reshape(8, 2, 3))
    assert pixel_key(a, "pilha") != pixel_key(a, "monetário")
    assert pixel_key(a, None) != pixel_key(None, a)


def test_non_contiguous_views_hash_like_their_copy():
    grid = np.arange(10 * 10 * 3, dtype=np.uint8).reshape(10, 10, 3)
    view = grid[2:6, 3:7]
    assert pixel_key(view) == pixel_key(view.copy())


def test_lru_never_grows_past_its_limit_and_drops_the_oldest():
    cache = PixelLRU(3)
    for i in range(10):
        cache.put(bytes([i]), i)
        assert len(cache) <= 3
    assert cache.get(bytes([6])) is None
    assert cache.get(bytes([9])) == 9


def test_reading_an_entry_keeps_it_alive():
    cache = PixelLRU(2)
    cache.put(b"a", 1)
    cache.put(b"b", 2)
    cache.get(b"a")
    cache.put(b"c", 3)
    assert cache.get(b"a") == 1 and cache.get(b"b") is None


def test_concurrent_writers_respect_the_limit():
    cache = PixelLRU(50)

    def write(start):
        for i in range(start, start + 500):
            cache.put(i.to_bytes(4, "little"), i)

    threads = [threading.Thread(target=write, args=(k * 1000,)) for k in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(cache) == 50
