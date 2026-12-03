"""TrueDiv: tracker local de loot para Path of Exile 2."""

import os

# O OpenBLAS do NumPy abre uma thread por núcleo (16 aqui) até para multiplicações
# pequenas; com o jogo ocupando a CPU, a cabeça de 25x1280 levava ~130 ms em vez de
# ~3 ms, e as threads ainda disputavam CPU com o jogo. Precisa valer antes de o
# NumPy carregar, por isso fica aqui; quem já definiu a variável tem precedência.
# OpenBLAS com 1 thread (S3/velocidade r4): a captura multiplica matrizes em várias threads ao mesmo tempo
# (monetário, NCC, ensemble), e com 2 o pool de threads do OpenBLAS era disputado entre elas. Com 1, a thread
# principal ficou ~5 ms mais rápida no nativo (A/B pareado) e a CPU gasta cai; os resultados saem iguais.
_THREADS = {"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "2", "MKL_NUM_THREADS": "2"}
for _var, _n in _THREADS.items():
    os.environ.setdefault(_var, _n)

# O OpenCV também abre uma thread por núcleo: com 2, o tempo por inventário é o mesmo e a
# CPU gasta cai ~30% (medido nos 425 prints da web), CPU que fica para o jogo. O servidor
# de preços (Dockerfile + requirements-feed.txt) roda sem OpenCV, então ele é opcional aqui.
try:
    import cv2  # noqa: E402  (depois das variáveis acima)
except ImportError:
    pass
else:
    cv2.setNumThreads(2)
