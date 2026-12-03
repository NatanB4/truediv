"""Parte do `Engine` que diz se a volta pendente sem imagem ainda pode ser provada.

A leitura tardia (a próxima leitura completa no Hideout) só vale como a chegada do mapa se o motor
viu tudo o que aconteceu com a bolsa desde a volta. Ela deixa de provar a chegada quando:
- a captura da volta mostrou a grade sem certificar um quadro (`capture_saw_grid`);
- uma abertura acabou sem leitura completa (`close_unread`, `leave_hideout`);
- o motor ficou sem ver: `BLIND_CHECKS` checagens seguidas sem screenshot (`screen_blind`), mais
  de `UNWATCHED_SECONDS` sem checar no Hideout (`not_watching`) ou o banco (travado por outro programa) segurou o
  laço por mais de `DB_LATE` desde a checagem anterior, com o jogo em foco (`db_late`; vale também para a captura da
  volta que começou atrasada por isso);
- entre a primeira vista da bolsa depois da volta (o primeiro quadro com a grade aberta, mesmo que
  essa abertura tenha fechado sem leitura) e a leitura mudou algo além de ícone chegando: célula
  vazia com item, ocupada que esvaziou, célula coberta que agora mostra item, ou pilha com outro
  número (`covered_read.since_first` e `stack_changes`).
Aí a entrada fecha como não lida (`RunTracker.inventory_moved`), nunca com loot; a troca de base à
mão continua possível.
"""

from datetime import datetime

import numpy as np

from truediv import capture_status as status, covered_read
from truediv.capture_art import cell_art
from truediv.contracts import SnapshotResult

# Screenshots seguidos falhando com a volta pendente. Até dois (0,3 s entre dois quadros bons)
# ninguém abre o baú, mexe e fecha; uma falha isolada não custa a leitura.
BLIND_CHECKS = 3
DB_LATE = 0.5  # o banco não pode esconder mais que isto: em 1 s dá para abrir o baú e tirar um item
UNWATCHED_SECONDS = 3.0  # laço do motor parado (disco, suspensão): o que houve nesse tempo não foi visto


def _now() -> datetime:
    return datetime.now().astimezone()


class ReturnProofMixin:
    """Usa `_passive`, `tracker`, `reader`, `_pieces` e `_log_attempt` do `Engine`."""

    def _return_unproven(self, reason: str) -> None:
        """A volta pendente sem imagem não dá mais para comprovar: a próxima leitura completa fecha a
        entrada como não lida. Com a imagem da volta parcial, quem confere é `return_view`."""
        tracker = self.tracker
        if tracker.return_provable and getattr(self, "_return_image", None) is None:
            tracker.inventory_moved()
            self._log_attempt(status.base_event(_now(), False, reason, tracker))

    _spent_polled = 0.0  # `_db_spent` (engine_screen.py) na conferência anterior do log
    _spent_seen = 0.0  # e na última vez em que o motor olhou o jogo
    _db_spent = 0.0

    def _db_seen(self, focused: bool) -> None:
        """O motor olhou o jogo agora. `focused`: em foco; sem ele o jogador não mexe na bolsa, e a espera não conta."""
        unseen, self._spent_seen = self._db_spent - self._spent_seen, self._db_spent
        if focused and unseen > DB_LATE:
            self._return_unproven("db_late")

    def _watch(self, now: float, seen: bool) -> None:
        """Cada checagem da passiva: `seen` False = o screenshot falhou."""
        state = self._passive
        if not seen:
            state.blind += 1
            if state.blind == BLIND_CHECKS:
                self._return_unproven("screen_blind")
            return
        if state.watched and now - state.watched > UNWATCHED_SECONDS:
            self._return_unproven("not_watching")
        state.blind, state.watched = 0, now

    def _first_frame(self, frame: np.ndarray) -> None:
        """Primeiro quadro de uma abertura. O primeiro desde a volta (ou desde a última leitura
        completa) fica guardado: é o que já estava na bolsa, e a leitura que fechar a volta tem de
        bater com ele, mesmo depois de fechar e abrir de novo. Sem leitura ainda neste estado da
        passiva, as células ocupadas dele valem como as da última leitura: ícone ou tooltip que
        muda uma delas não é mexida; item em célula vazia, sim."""
        state = self._passive
        if state.first_frame is None:
            state.first_frame = frame
        if state.signature is None and not state.read_busy:
            state.read_busy = frozenset(cell_art(frame))

    def _first_sight(self, frame: np.ndarray, result: SnapshotResult) -> None:
        """Leitura completa. Com a volta pendente sem imagem, ela só prova a chegada se a bolsa é a
        da primeira vista depois da volta (só ícone pode ter chegado desde então)."""
        first, self._passive.first_frame = self._passive.first_frame, None  # a próxima vista começa desta leitura
        if first is None or first is frame or not self.tracker.return_provable:
            return
        reason, both = covered_read.since_first(first, frame)
        if reason is None:
            # Pilha = item reconhecido de uma célula: o número do canto tem de ser o mesmo.
            stacks = {cell for piece in self._pieces(result) if piece.key is not None and len(piece.cells) == 1
                      for cell in piece.cells}
            quantity = getattr(self.reader, "read_quantity", None)
            if covered_read.stack_changes(first, frame, both & stacks, quantity):
                reason = "stack_after_open"
        if reason:
            self._return_unproven(reason)
