"""Cor do glifo do stack: o número é branco; brilho dourado da arte não é dígito.

O corte de branco do canto (cinza alto e saturação por pixel <= `digit_max_saturation`) deixa passar o
reflexo claro de ícones dourados (Exalted Orb, por exemplo), que vira um dígito a mais ("20" lido como
204) ou um dígito sozinho num item sem pilha. O número tem R ~ B em todos os pixels; o dourado tem o
vermelho bem acima do azul. A média de (R - B) no componente separa os dois.

Origem do limiar (amostras rotuladas):
- 1492 glifos de pilhas >= 2 lidas certo: (R - B) médio até 7,6 (p99,9 7,5);
- maior valor em qualquer leitura certa: 21,4 (glifo isolado lido como "1" em célula de pilha 1);
- reflexos dourados lidos como dígito nos erros: 28,2 a 32,3.
O corte fica no meio entre 21,4 e 28,2, para não mexer em nenhuma leitura certa.
"""

from __future__ import annotations

import cv2
import numpy as np

MAX_WARM_TINT = 25.0
# Os dígitos de um mesmo número têm a mesma cor. Diferença de (R - B) para o primeiro glifo da linha nas
# 991 leituras certas de 2+ dígitos (amostras de medição): -15,2 a +10,5.
# Arte azul-esverdeada do Tul's Catalyst lida como "1" depois do "10" (amostra de medição): -45. Corte no meio: 30.
MAX_TINT_SPREAD = 30.0


def warm_tint(cell_bgr: np.ndarray, x: int, y: int, mask: np.ndarray) -> float:
    """Média de (R - B) nos pixels do componente (`mask` com origem em x, y no recorte da célula)."""
    h, w = mask.shape
    blue, _, red, _ = cv2.mean(cell_bgr[y : y + h, x : x + w], mask.view(np.uint8))  # ~1,5 µs por componente
    return red - blue

