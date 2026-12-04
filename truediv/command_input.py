"""Números e ids dos comandos do overlay, conferidos antes de qualquer uso.

A ponte do Electron só filtra os nomes dos campos. Sem esta conferência, `int(True)` e `int(1.5)` viravam o id 1
(apagavam ou ativavam a estratégia errada), e um inteiro acima do que o SQLite guarda (`2**64`, que o
`JSON.stringify` manda assim) ou um `1e999` (infinito no Python) estouravam dentro do comando.
"""

import math

from truediv.messages import message_text
SQLITE_MAX = 2**63 - 1  # maior inteiro que o SQLite guarda
OUT_OF_RANGE = message_text("engine.command.number_out_of_range")


def is_int(value: object) -> bool:
    """Inteiro de verdade: `True` não é 1 e `1.5` não é 1."""
    return isinstance(value, int) and not isinstance(value, bool)


def strict_id(value: object) -> int | None:
    """Id de banco: inteiro de verdade, de 1 até o maior inteiro do SQLite; senão None."""
    return value if is_int(value) and 0 < value <= SQLITE_MAX else None


def out_of_range(message: object) -> bool:
    """O pedido traz um número que nenhum comando aceita (float não finito ou inteiro fora do SQLite)? Só percorre: o
    texto do caminho de cada elemento multiplicava por milhares a memória de um pedido pequeno."""
    stack: list[object] = [message]
    while stack:
        value = stack.pop()
        if isinstance(value, float) and not math.isfinite(value):
            return True
        if is_int(value) and not -SQLITE_MAX - 1 <= value <= SQLITE_MAX:
            return True
        if isinstance(value, dict):
            stack.extend(value.values())
        elif isinstance(value, list):
            stack.extend(value)
    return False
