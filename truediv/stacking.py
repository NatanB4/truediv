"""Itens que não empilham: a pilha lida no canto não multiplica o valor, a quantidade é sempre 1.

Uma lista só para o leitor monetário (unique_money), o rótulo da conferência e o catálogo:
- ids revisados nas fichas do PoE2DB (`catalog._NON_STACKABLE_IDS`, fora do catálogo de moedas) e os Crisis
  Fragments (`contracts.CRISIS_FRAGMENT_IDS`), pelo id da arte (sem o "exchange:" das artes oficiais) ou pelo
  nome (a arte do RePoE vem sem id: Raven's Reflection, Kulemak's Invitation...);
- tipos inteiros: tábuas e waystones (decisão do projeto), Breachstones, chaves de relicário e gemas
  de suporte Lineage. Nos rótulos completos de desenvolvimento (amostras de medição), nenhuma célula
  desses tipos ou ids tem pilha (18 gemas Lineage).
O cache das bases do RePoE não traz o tamanho da pilha, e o nome da classe não prova nada
(`PinnacleKeyStackable` são os Crisis Fragments, que não empilham): só entra o que foi conferido. As chaves
oficiais fora da lista do PoE2DB (Olroth's, Xesht's, Ritualistic Reliquary Key, tipo Fragments) ficam de fora
até alguém conferir a ficha.
"""
from .catalog import _NON_STACKABLE_IDS
from .contracts import CRISIS_FRAGMENT_IDS
from .money_reader import Art, exchange_id

SINGLE_IDS = _NON_STACKABLE_IDS | CRISIS_FRAGMENT_IDS
SINGLE_KINDS = frozenset({"Tablet", "Waystone", "Breachstone", "VaultKey", "LineageSupportGems"})
_EXCHANGE = "exchange:"


def stacks(art: Art) -> bool:
    """A arte é de um item que empilha? (False: a quantidade é 1, qualquer que seja o número do canto.)"""
    if art.kind in SINGLE_KINDS:
        return False
    ids = {exchange_id(art.name).removeprefix(_EXCHANGE)}
    if art.item_id:
        ids.add(art.item_id.removeprefix(_EXCHANGE))
    return not ids & SINGLE_IDS
