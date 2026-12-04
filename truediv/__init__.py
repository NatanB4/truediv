"""TrueDiv: local loot tracker for Path of Exile 2."""

import os

# NumPy's OpenBLAS starts one thread per core (16 here), even for small matrix
# multiplications. With the game using the CPU, the 25x1280 head took ~130 ms instead of
# ~3 ms, and the threads also competed with the game for CPU time. This must take effect
# before NumPy loads, so it goes here. Any existing setting takes precedence.
# OpenBLAS with 1 thread (S3/velocidade r4): capture multiplies matrices in several threads at once
# (currency, NCC, ensemble), and with 2 they competed for the OpenBLAS thread pool. With 1, the main
# thread was ~5 ms faster on native captures (paired A/B), CPU usage dropped, and the results were identical.
_THREADS = {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "2", "MKL_NUM_THREADS": "2"}
for _var, _n in _THREADS.items():
    os.environ.setdefault(_var, _n)

# OpenCV also starts one thread per core. With 2, time per inventory stays the same and CPU
# usage drops by ~30% (measured on the 425 web screenshots), leaving that CPU time for the game.
# The price server (Dockerfile + requirements-feed.txt) runs without OpenCV, so it is optional here.
try:
    import cv2  # noqa: E402  (after the variables above)
except ImportError:
    pass
else:
    cv2.setNumThreads(2)
