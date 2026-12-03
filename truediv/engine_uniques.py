"""Parte do `Engine` dos únicos não identificados: guarda as peças de cada volta de mapa, mostra na dashboard
e troca a chave `unique_unidentified` pelo `unique:<nome>` que o jogador escolheu (com desfazer).

O nome só vale se estiver no catálogo de únicos (`UniqueReader.label_item`); texto livre é recusado. O preço
é o das cotações em uso na hora da escolha, com a procedência (`Pricing.reprice`), e não muda depois.
"""

from datetime import datetime
import sqlite3

from truediv import base_choice
from truediv.contracts import UNIDENTIFIED_UNIQUE_KEY
from truediv.engine_guard import message_for
from truediv.quality_store import RunKey
from truediv.runs import Inventory, Spot, Stack, counted
from truediv.quotes import resized
from truediv.unique_picks import UNIQUE_PREFIX, PickStatus, new_pieces, translate

UNIQUE_COMMANDS = {"unique_identify", "unique_unidentify"}
KEPT_READS = 8  # peças das últimas leituras, para comparar a volta com a base


def unique_spots(pieces) -> tuple[Spot, ...]:
    """Únicos, com ou sem nome, das peças lidas com posição (`return_view.Piece`): o RunTracker casa a mesma
    peça na base e na volta pelo contorno, mesmo que o leitor tenha dado outra chave (loot_diff.held)."""
    return tuple(Spot(piece.cells, piece.key) for piece in pieces
                 if piece.key == UNIDENTIFIED_UNIQUE_KEY or (piece.key or "").startswith(UNIQUE_PREFIX))


class UniquesMixin:
    """Usa `picks` (UniquePicks), `quality`, `tracker`, `store`, `community`, `payloads` e `unique_reader`."""

    # Leitura
    def _keep_unidentified(self, read_id: int, pieces: tuple) -> None:
        """Peças não identificadas da leitura que acabou de ser gravada (preenchidas em engine_reading.py)."""
        kept = self.__dict__.setdefault("_unidentified_reads", {})
        kept[read_id] = tuple(pieces)
        while len(kept) > KEPT_READS:
            kept.pop(next(iter(kept)))

    def _add_unidentified(self, read_id: int, back) -> None:
        """Volta de mapa com único não identificado no loot: uma linha por peça nova (na transação aberta)."""
        kept = self.__dict__.get("_unidentified_reads", {})
        pieces = self._new_unidentified(kept.get(read_id, ()), kept.get(back.base_ref, ()), back)
        self.picks.add_pieces((back.run.started_at.isoformat(), back.run.seed), back.entry, pieces, commit=False)

    @staticmethod
    def _new_unidentified(after: tuple, base: tuple, back) -> list:
        """Peças não identificadas da volta que são loot (nenhuma, se o loot não tem único a confirmar)."""
        stack = back.loot.get(UNIDENTIFIED_UNIQUE_KEY)
        return new_pieces(after, base, stack.quantity) if stack is not None else []

    def _unidentified(self, payload: dict) -> list[dict]:
        """Peças à vista de um mapa: tantas quanto o loot conta (as sem linha vêm sem sugestões)."""
        quantity = next((item["quantity"] for item in payload.get("loot", []) if item["id"] == UNIDENTIFIED_UNIQUE_KEY), 0)
        if not quantity:
            return []
        rows = self.picks.pending((payload["started_at"], payload["seed"]))[:quantity]
        shown = [{"id": row["id"], "candidates": row["candidates"], "confidence": row["confidence"],
                  "row": row["row"], "col": row["col"]} for row in rows]
        return shown + [{"id": None, "candidates": [], "confidence": None, "row": None, "col": None}
                        for _ in range(quantity - len(shown))]

    def _through_names(self, key: RunKey, entry: int | None, inventory: Inventory) -> Inventory:
        """Loot de uma entrada como está no mapa: com os nomes já escolhidos no lugar dos não identificados."""
        picks = getattr(self, "picks", None)
        return translate(inventory, picks.named(key, entry)) if picks is not None else inventory

    # Comandos
    def _unique_command(self, command: str, message: dict) -> None:
        try:
            notice = self._u_identify(message) if command == "unique_identify" else self._u_unidentify(message)
        except ValueError as error:  # entrada inválida: a mensagem é esperada e vai para o usuário
            self.emit({"type": "error", "message": str(error)})
            return
        except (sqlite3.Error, OSError) as error:  # nunca erro cru na tela; o detalhe fica no log
            self.log(f"Nome do único não gravado: {type(error).__name__}.", show=False)
            text = message_for(error, "Não foi possível salvar o nome do único. Tente de novo.", command=True)
            self.emit({"type": "error", "message": text})
            return
        self.emit(notice)
        self.stats.invalidate()  # o lucro do mapa mudou
        self.tracker.version += 1
        self.publish(force=True)

    def _unique_target(self, item_id: object) -> tuple[str, str, float]:
        """(chave, nome, valor) de um único do catálogo; qualquer outra coisa é recusada."""
        reader = getattr(self, "unique_reader", None)
        if reader is None:
            raise ValueError("O catálogo de únicos ainda não carregou. Tente de novo em instantes.")
        found = reader.label_item(item_id) if isinstance(item_id, str) and item_id.startswith(UNIQUE_PREFIX) else None
        if found is None or item_id == UNIDENTIFIED_UNIQUE_KEY:
            raise ValueError("Escolha o único na lista do catálogo.")
        return item_id, found[0], found[1]

    def _counted_loot(self, key: RunKey) -> Inventory:
        run = next((r for r in self.tracker.runs if (r.started_at.isoformat(), r.seed) == key), None)
        if run is not None:
            return run.counted_loot
        state, found = self.quality.run_state(key), self.store.run_loot(*key)
        if state is None or found is None:
            raise ValueError("Esse mapa não está mais no histórico.")
        return counted(state[0], found[1])

    def _raw_loot(self, key: RunKey) -> Inventory:
        """Loot gravado do mapa (sem tirar os "não foi drop"): é nele que a troca acontece."""
        run = next((r for r in self.tracker.runs if (r.started_at.isoformat(), r.seed) == key), None)
        if run is not None:
            return run.loot
        state = self.quality.run_state(key)
        if state is None:
            raise ValueError("Esse mapa não está mais no histórico.")
        return state[0]

    def _u_identify(self, message: dict) -> dict:
        key = self._run_key(message)
        item_id, name, unit = self._unique_target(message.get("item_id"))
        loot = self._counted_loot(key)
        unknown = loot.get(UNIDENTIFIED_UNIQUE_KEY)
        if unknown is None:
            raise ValueError("Este mapa não tem mais único a confirmar.")
        pick_id, pending = message.get("id"), self.picks.pending(key)
        if pick_id is None and len(pending) >= unknown.quantity:
            pick_id = pending[0]["id"]  # todas as peças têm linha: a primeira à vista
        if pick_id is not None:
            pick = self.picks.get(pick_id)
            if pick is None or (pick["started_at"], pick["seed"]) != key:
                raise ValueError("Essa peça não está mais à vista neste mapa.")
            if pick["status"] != PickStatus.PENDING:
                raise ValueError("Esse único já tem nome. Abra o mapa de novo para ver o estado atual.")
        stack = self.community.pricing.reprice({item_id: Stack(1, unit)})[item_id]
        gone = resized(unknown, 1)
        at, made = datetime.now().astimezone(), [pick_id]

        def evidence(write):
            if pick_id is None:  # peça sem linha (mapa antigo ou base trocada): a linha nasce na mesma transação
                made[0] = self.picks.name_new(key, at, item_id, stack, gone, write)
            else:
                self.picks.name(pick_id, at, item_id, stack, gone, write)

        self._change_run(
            key, lambda run_loot, missing, stale: (
                base_choice.swap_entry_loot(run_loot, {UNIDENTIFIED_UNIQUE_KEY: gone}, {item_id: stack}), missing, stale),
            evidence)
        pick_id = made[0]
        return {"type": "notice", "message": f"{name} entrou no loot deste mapa no lugar do único a confirmar.",
                "undo": {"cmd": "unique_unidentify", "id": pick_id, "item_id": UNIDENTIFIED_UNIQUE_KEY}}

    def _u_unidentify(self, message: dict) -> dict:
        pick = self.picks.get(message.get("id"))
        if pick is None or pick["status"] != PickStatus.NAMED:
            raise ValueError("Esse único já voltou a ficar sem nome.")
        key, item_id, stack, gone = (pick["started_at"], pick["seed"]), pick["item_id"], pick["stack"], pick["removed"]
        present = self._raw_loot(key).get(item_id)
        if present is None or present.quantity < stack.quantity:  # a base trocada à mão já tirou a peça do loot
            raise ValueError("A base deste mapa mudou e esse único saiu do loot. Volte à base automática para desfazer.")
        self._change_run(
            key, lambda run_loot, missing, stale: (
                base_choice.swap_entry_loot(run_loot, {item_id: stack}, {UNIDENTIFIED_UNIQUE_KEY: gone}), missing, stale),
            lambda write: self.picks.unname(pick["id"], datetime.now().astimezone(), write))
        return {"type": "notice", "message": "O único voltou a ficar sem nome neste mapa."}
