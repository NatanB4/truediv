"""Marca da peça carregada: a leitura com o tooltip por cima (truediv/covered_read.py) repassa o valor da leitura
anterior, e o leitor só entrega `float` puro. Quem reconhece a peça é a marca: um valor igual lido agora não a tem."""


class Official(float):
    """Valor oficial. `own`: saiu de uma cotação do próprio item (e não de outro candidato da mesma arte)."""

    def __new__(cls, value: float, own: bool = False) -> "Official":
        found = super().__new__(cls, value)
        found.own = own
        return found


class Used(float):
    """Valor unitário de uma pilha já avaliada, com o oficial de onde saiu e a liga (`era`) em que valia."""

    def __new__(cls, value: float, official: float = 0.0, era: object = None) -> "Used":
        found = super().__new__(cls, value)
        found.official, found.era = official, era
        return found
