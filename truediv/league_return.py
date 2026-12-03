"""Volta pendente na primeira escolha de liga (nenhuma → A).

O mapa saiu sem liga escolhida e a captura da volta ainda não foi lida quando o jogador escolhe a liga. A
volta vai para o tracker novo e é lida como a de qualquer mapa: as quantidades ficam, sem cotação (o mapa
não tinha liga, e as cotações em uso já são as da escolhida), e o mapa fecha logo depois da leitura. Loot
todo sem cotação deixa o lucro "?" (`confidence.MOSTLY_UNPRICED`), fora das taxas, nunca 0.

Na troca de uma liga para outra nada é levado: trocar de liga é trocar de personagem, e a bolsa lida
depois pode ser a de outro. A entrada fica marcada, sem loot (engine_league.py).
"""

from truediv.quotes import SOURCE_NONE, Inventory, stamped

# O que a volta precisa para ser lida: se ainda espera e se ainda se prova, a base da entrada (grade,
# contornos, referência e hora), a entrada no mapa, a última falha e o relógio do trecho no Hideout.
# A base da próxima entrada e a referência do consumo ficam para trás: são grades de antes da escolha.
_RETURN = ("_awaiting_return", "_return_clean", "_entry_baseline", "_entry_baseline_ref", "entry_base_at",
           "_entry_spots", "_entry_pending_quantities", "_entered_at", "last_failure", "since", "_heading", "clock_shift")


def carry(old, new) -> None:
    """Leva a volta pendente de `old` para `new` (os dois `RunTracker`, `new` já com os mapas de `old`)."""
    for name in _RETURN:
        setattr(new, name, getattr(old, name))
    new.carried = old.current


def without_quotes(loot: Inventory) -> Inventory:
    """O loot com as quantidades lidas e sem cotação nenhuma."""
    return {key: stamped(stack.quantity, None, SOURCE_NONE) for key, stack in loot.items()}
