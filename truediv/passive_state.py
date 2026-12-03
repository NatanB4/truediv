"""O que a leitura passiva do Hideout (engine_capture.py) guarda de uma checagem para a outra."""

from dataclasses import dataclass, field

import numpy as np


@dataclass
class _Passive:
    next_check: float = 0.0
    last_read: float = 0.0
    signature: np.ndarray | None = None  # do quadro bruto da última leitura feita
    read_signature: np.ndarray | None = None  # da última leitura, com as células cobertas recuperadas
    previous: np.ndarray | None = None  # da checagem anterior, para exigir imagem parada
    previous_flat: frozenset = frozenset()  # células sem arte da checagem anterior (ícones carregando)
    partial: np.ndarray | None = None  # grade da última leitura parcial: relida uma vez, parada
    steady: np.ndarray | None = None  # última grade parada vista nesta abertura (para "mexeu")
    steady_flat: frozenset = frozenset()
    last_frame: np.ndarray | None = None  # último quadro aberto diferente da leitura, não lido
    last_stable: bool = False  # esse quadro foi confirmado por duas checagens iguais
    quiet_until: float = 0.0  # fechamento do inventário que o TrueDiv abriu
    fade_since: float | None = None  # primeiro quadro esmaecido nesta sequência
    unready: np.ndarray | None = None  # último quadro parado que não passou no teste de ícones
    # Grade de antes de um salto entre duas checagens com as mesmas células sem arte (item movido,
    # tirado do baú, ou um tooltip aparecendo). Com volta pendente, o salto é confirmado como
    # "mexeu" na próxima grade parada, salvo se a diferença ficar só sob células sem arte.
    jump_from: np.ndarray | None = None
    jump_hidden: frozenset = frozenset()  # células sob o tooltip do quadro de antes do salto
    hand_jump: bool = False  # salto local (poucas células) desde a última grade parada
    last_sig: np.ndarray | None = None  # miniatura de `last_frame`
    # Células ocupadas (tingidas) da última leitura: só elas podem estar sob um tooltip. Célula
    # que estava vazia e agora aparece sem arte é item novo (com o tooltip por cima), não tooltip.
    read_busy: frozenset = frozenset()
    read_art: dict[tuple[int, int], tuple[int, bool, bool]] = field(default_factory=dict)
    unready_hidden: tuple = ()  # células sem arte do último quadro parado que não passou
    touched: frozenset = frozenset()  # células mexidas de verdade desde a última leitura
    previous_frame: np.ndarray | None = None  # quadro da checagem anterior (caixa do tooltip no salto)
    read_pieces: list | None = None  # peças (com posição) da última leitura completa
    last_wait: float = 0.0  # última linha `event=wait` no capture_log
    wait_reason: str | None = None
    equal_tries: int = 0  # releituras da grade igual à lida com a base suja
    # Grade parada vista nesta abertura e não lida completa (tooltip, ícones, leitura parcial). Com
    # volta pendente sem imagem, fechar assim encerra a recuperação: a entrada fica não lida.
    unread_sight: bool = False
    first_frame: np.ndarray | None = None  # primeira vista da grade desde a volta ou a última leitura completa
    blind: int = 0  # checagens seguidas sem screenshot
    watched: float = 0.0  # última checagem que viu a tela (ou o jogo sem foco)
