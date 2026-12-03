"""Famílias de itens com o mesmo ícone cujo nome só muda no "(Level N)": Thaumaturgic Flux e gemas Uncut.

O ícone é igual em todos os níveis: a correlação empata e escolhia um nível qualquer, que ainda mudava com a
posição na bolsa (B1 da revisão do leitor, 28/11/2026; o valor do Flux varia até 144× entre os níveis). O membro
sai do algarismo romano do canto (`roman.read_level`):
- nível lido e presente na família: esse membro;
- nível lido que a família não tem: no leitor de moedas, nenhum (a célula fica para o leitor monetário, que tem
  os níveis do catálogo oficial); no leitor monetário, que já tem todos, vale a regra de baixo;
- sem leitura segura: o mais barato entre os que têm cotação. Sem nenhuma cotação ou em empate, o menor nível.
"""
import re
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")
LEVEL = re.compile(r"\s*\(Level (\d+)\)$")


def level_of(name: str) -> int | None:
    """N de um nome "... (Level N)"; None se o nome não tem nível."""
    found = LEVEL.search(name)
    return int(found.group(1)) if found else None


def cheapest(members: dict[int, T], price: Callable[[T], float | None]) -> T:
    """O menor preço cotado vem primeiro. Sem preço, vale apenas a ordem por nível."""
    def order(pair: tuple[int, T]) -> tuple[float, int]:
        value = price(pair[1])
        return (float("inf") if value is None else value, pair[0])

    return min(members.items(), key=order)[1]


def pick(members: dict[int, T], level: int | None, price: Callable[[T], float | None]) -> T | None:
    """Membro pelo nível lido no leitor de moedas: o do nível, None se a família não tem esse nível, ou o mais
    barato se o romano não leu."""
    if level is None:
        return cheapest(members, price)
    return members.get(level)
