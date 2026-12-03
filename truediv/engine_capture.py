"""Captura e leitura do motor: grade na volta do mapa, leitura passiva no Hideout e snapshot.

Cada leitura ganha um selo (completa, parcial ou falha, em `truediv/read_quality.py`): só a
completa vira base ou conta loot. Cada tentativa vira uma linha em `capture_log` e muda o
`state.capture` do overlay na hora (`truediv/capture_status.py`).
"""

from datetime import datetime
from pathlib import Path
import time

from mss.exception import ScreenShotError
import numpy as np

from truediv import capture_log, capture_status as status, covered_read, return_view
from truediv.capture import STABLE_DELTA, Outcome, capture_grid, cell_delta, save_capture, signature
from truediv.capture_art import art_report, cell_art
from truediv.contracts import SnapshotResult
from truediv.db_trouble import disk_full
from truediv.engine_covered import CoveredReadMixin
from truediv.engine_proof import ReturnProofMixin
from truediv.engine_focus import FocusWaitMixin
from truediv.engine_guard import DISK_FULL, stack
from truediv.engine_reading import ReadingMixin
from truediv.engine_uniques import unique_spots
from truediv.inventory_space import free_cells
from truediv.layout import inventory_is_open
from truediv.log_watcher import HideoutArrival
from truediv.map_median import median_comparison
from truediv.passive_state import _Passive  # noqa: F401 - reexportado (engine_sessions)
from truediv.payloads import display_area
from truediv.grid_change import changed_set, differs as _differs, fading, hand_cells, local_jump
from truediv.read_quality import Assessment, Quality, flat_cells
from truediv.runs import Inventory, inventory_from, merge, value_of
from truediv.windows_capture import WindowsInventory

# No Hideout a passiva checa a cada 0,1 s (~7 ms por checagem: grab, grade aberta e miniatura):
# pôr um item e fechar logo não passa batido. No mapa e no loading ela não roda (Engine.run).
PASSIVE_SECONDS = 0.1
PASSIVE_MIN_READ_GAP = 0.6  # só para reler a mesma grade parcial
# Depois de o TrueDiv fechar o inventário que abriu, o fade do fechamento ainda parece aberto:
# a passiva ignora os quadros até ver a grade fechada ou por este tempo.
CLOSE_QUIET_SECONDS = 1.0
CAPTURE_FAILED = "Não foi possível ler o inventário nesta volta. O detalhe ficou no truediv.log."
IMAGE_UNSAVED = "A volta foi lida e o loot entrou, mas a imagem da captura não foi salva. O detalhe ficou no truediv.log."
IMAGE_FULL = "Disco cheio: a volta foi lida e o loot entrou, mas a imagem da captura não foi salva. Libere espaço no disco."
IMAGE_ONLY = "A imagem da captura não foi salva."  # volta parcial ou sem base: o loot não entrou


def _now() -> datetime:
    return datetime.now().astimezone()


class CaptureMixin(ReadingMixin, CoveredReadMixin, ReturnProofMixin, FocusWaitMixin):
    """Parte do `Engine` que captura e lê o inventário. Usa os atributos montados no `Engine`."""

    capture_status: dict | None = None  # `state.capture`
    capture_log_path: Path | None = None  # JSONL das tentativas (o Engine põe ao lado do banco)

    def _set_capture(self, phase: str, at: datetime, quick: bool = False, **fields) -> None:
        """Muda o `state.capture` e publica na hora: a captura da volta bloqueia o loop (`quick`: sem ler o banco)."""
        self.capture_status = status.capture_state(phase, at, return_pending=self.tracker.pending, **fields)
        memory = getattr(self, "publish_memory", None) if quick else None
        if memory is not None:
            memory()
        else:
            self.publish(force=True)

    def _log_attempt(self, record: dict) -> None:
        """Uma linha por tentativa em `capture_log` (a gravação nunca levanta erro de disco)."""
        if self.capture_log_path is not None:
            capture_log.write(record, self.capture_log_path)

    def _on_arrival(self, arrival: HideoutArrival, desktop: WindowsInventory) -> None:
        self.log(f"Retorno de {display_area(arrival.map_area)} ao Hideout detectado.")
        self._return_image = None  # imagem da volta parcial anterior não vale para esta
        self._focus_wait = None
        if not desktop.focused_window(arrival.pid):
            self._passive = _Passive()  # como depois da captura: a passiva relê até a grade de antes do mapa
            self._db_seen(False)
            self._wait_focus(arrival)
            return
        self._capture_return(arrival, desktop)

    def _capture_return(self, arrival: HideoutArrival, desktop: WindowsInventory, ours: bool = False) -> None:
        self._db_seen(True)  # o banco segurou o laço depois da volta: o que houve nesse tempo não foi visto
        self._set_capture("reading", _now(), quick=True)
        capture, applied = None, False
        try:
            started = time.perf_counter()
            capture = capture_grid(desktop, arrival, lambda: self.tail.poll() is arrival, ours)
            elapsed = (time.perf_counter() - started) * 1000
            self.log(f"{capture.outcome.value} ({elapsed:.0f} ms)")
            # Depois de voltar do mapa (mesmo se a captura falhou), a passiva precisa reler
            # até uma grade igual à de antes do mapa (recupera volta perdida ou confirma base).
            self._passive = _Passive()
            # O TrueDiv abriu e fechou o inventário: o fade do fechamento não é o usuário. Tecla que não
            # abriu grade nenhuma não tem fechamento a ignorar (e a passiva precisa ver a 1ª abertura).
            if capture.attempts and capture.seen_open:
                self._passive.quiet_until = time.monotonic() + CLOSE_QUIET_SECONDS
            if capture.frame is None:
                if capture.outcome is Outcome.NO_FOCUS:  # perdeu o foco no meio: espera ele voltar
                    if capture.seen_open:  # grade à vista sem quadro certificado: a leitura tardia não prova
                        self._return_unproven("capture_saw_grid")
                    self._wait_focus(arrival, capture.left_open)
                    return
                self._return_failed(status.reason_of(capture), capture)
                return
            # Reconhecimento e gravação ficam depois de fechar o inventário.
            result, extras, ms = self._read_grid(capture.frame)
            quality = self._assess(capture.frame, result)
            if quality.complete:  # a passiva só relê se a grade mudar depois desta leitura
                self._passive.signature = self._passive.read_signature = signature(capture.frame)
                self._passive.read_art = cell_art(capture.frame)
                self._passive.read_busy = frozenset(self._passive.read_art)
                self._passive.read_pieces = self._pieces(result)
            self._snapshot(result, "volta", extras, ms, capture.frame, quality, capture)
            applied = True
            # Gravar o PNG depois: falha de disco não pode descartar a leitura já feita.
            save_capture(capture.frame, arrival, self.reader, self.out, result)
        except (ScreenShotError, ValueError, OSError) as error:
            if applied:  # só a imagem faltou: a leitura já entrou (e o loot, se a volta fechou)
                self.log(f"Imagem da volta não gravada: {type(error).__name__}\n{stack(error)}", show=False)
                done = (self.capture_status or {}).get("phase") == "done"
                self.log(IMAGE_ONLY if not done else IMAGE_FULL if disk_full(error) else IMAGE_UNSAVED)
                return
            self.log(f"Volta não lida: {type(error).__name__}\n{stack(error)}", show=False)
            self.log(DISK_FULL if disk_full(error) else CAPTURE_FAILED)
            self._return_failed(status.READ_ERROR, capture)  # não entrou no tracker: a entrada fica pendente

    def _revelation(self, run, loot: Inventory) -> dict:
        return self.payloads.revelation(run, loot, self.store.loot_revelation_reference(run),
                                        median_comparison(self.store, run))

    def _return_failed(self, reason: str, capture=None) -> None:
        at = _now()
        self.tracker.return_failed(at, reason)
        self._log_attempt(status.attempt_record(at, "return", capture=capture, reason=reason,
                                                base_id=self.tracker.entry_base_ref,
                                                base_at=self.tracker.entry_base_at))
        self._set_capture("failed", at, reason=reason, base_at=self.tracker.entry_base_at)
        if capture is None or capture.seen_open:  # sem saber o que a captura viu, vale o lado seguro
            self._return_unproven("capture_saw_grid")

    def _passive_check(self, desktop: WindowsInventory) -> None:
        """Lê a grade quando o próprio usuário abre o inventário no Hideout. Sem teclas.

        Grade parada (duas checagens iguais, ícones prontos) e diferente da última leitura: lê na
        hora. Ao fechar ou sair do Hideout, o último quadro parado não lido é lido; quadro mexendo
        só suja a base se for mexida de mão (salto local), nunca o fade do fechamento. Tooltip ou
        ícone chegando nunca é mudança nem base. Os quadros do fechamento feito pelo TrueDiv são
        ignorados, e falha de screenshot não suja a base (mas tira a prova da volta pendente:
        engine_proof.py)."""
        now = time.monotonic()
        state = self._passive
        if now < state.next_check:
            return
        state.next_check = now + PASSIVE_SECONDS
        pid = self.tail.watcher.pid
        try:
            window = desktop.focused_window(pid) if pid else None
            frame = desktop.grab_grid(window) if window else None
            is_open = frame is not None and inventory_is_open(frame)
        except (ScreenShotError, ValueError, OSError):
            self._watch(now, False)
            return  # falha de captura de tela não é mudança no inventário
        self._watch(now, True)
        self._db_seen(bool(window))
        if frame is not None and (health := getattr(self, "health", None)) is not None:
            health.see(self._engine_guard, desktop, window, frame)
        if now < state.quiet_until:
            if not is_open:
                state.quiet_until = 0.0  # grade fechada: acabou o fechamento
            return
        if not is_open:
            if window:  # fechou (com o jogo em foco): o que ficou sem leitura decide a base
                self._passive_closed(now)
            state.previous = state.steady = state.jump_from = None
            return
        try:
            self._passive_open(frame, now)
        except (ScreenShotError, ValueError, OSError):
            return

    def _passive_open(self, frame: np.ndarray, now: float) -> None:
        state = self._passive
        current = signature(frame)
        prior = state.previous if state.previous is not None else state.read_signature
        if prior is not None and fading(current, prior):
            if state.fade_since is None:
                state.fade_since = now
            if now - state.fade_since < CLOSE_QUIET_SECONDS:
                return  # conserva o último quadro legível e as mexidas já vistas
        state.fade_since = None
        if state.previous is None:
            self._first_frame(frame)
            # Guarde mudanças visíveis desde a última leitura caso a grade feche antes de reler.
            # Uma variação uniforme de brilho mantém o desenho da grade.
            if state.read_signature is not None and np.ptp(current - state.read_signature) > STABLE_DELTA:
                changed = changed_set(current, state.read_signature)
                known = changed & state.read_busy
                missing = art_report(frame).missing if known else ()
                art = cell_art(frame) if known else {}
                unread, confirmed = self._opening_changes(frame, current, changed, missing, art)
                if confirmed:
                    state.touched |= confirmed  # uma leitura composta não pode recuperar as peças antigas
                    self._base_dirty("moved")
                if unread:
                    state.last_frame, state.last_stable, state.last_sig = frame, False, current
        moving = state.previous is not None and cell_delta(current, state.previous) > STABLE_DELTA
        if moving:
            hand = hand_cells(current, state.previous, state.read_busy)
            if state.previous_frame is not None:  # tooltip aparecendo/sumindo não é mexida
                hand = {cell for cell in hand if not covered_read.is_box(state.previous_frame, cell)
                        and not covered_read.is_box(frame, cell)}
                # item tirado ou posto numa célula (troca de ocupação), mesmo se ela estava ocupada
                hand |= covered_read.flips(state.previous_frame, frame, changed_set(current, state.previous))
            state.touched |= frozenset(hand)
        if state.previous is None or moving:
            flat = frozenset(flat_cells(frame))
            # Salto com as mesmas células sem arte: não é ícone chegando (isso muda as lisas).
            # O salto só suja a base se houver mudança fora da caixa do tooltip.
            if moving and hand and flat == state.previous_flat and local_jump(current, state.previous, state.read_busy):
                state.hand_jump = True  # mexida de mão: se fechar sem a imagem parar, a base suja
            if moving and flat == state.previous_flat and state.jump_from is None:
                state.jump_from = state.previous
                state.jump_hidden = self._hidden_at_jump_start()
            state.previous_flat = flat
        stable = state.previous is not None and not moving
        state.previous, state.previous_frame = current, frame
        if state.signature is not None and not _differs(current, state.signature):
            # Igual à última leitura: nada pendente (o teste de ícones, caro, só roda em mudança).
            state.last_frame = state.unready = state.jump_from = None
            state.hand_jump, state.touched = False, frozenset()
            state.steady, state.steady_flat = current, frozenset()
            # Base suja e a grade voltou à lida: relê, com o intervalo mínimo e no máximo 2 vezes
            # por grade (a parcial repetida não vira laço de leituras).
            if (not self.tracker.last_inventory_fresh and stable and state.equal_tries < 2
                    and now - state.last_read >= PASSIVE_MIN_READ_GAP and art_report(frame).ready):
                state.equal_tries += 1
                self._passive_read(frame, current, now)
            else:
                self._wait(now, "partial_repeat" if state.equal_tries >= 2 else "same_as_signature")
            return
        state.equal_tries = 0
        if not stable:
            # Mexendo (ou a grade sumindo no fechamento): só um quadro parado confirma mudança.
            self._wait(now, "not_stable")
            return
        state.hand_jump = False  # a imagem parou: o quadro parado decide (lê, anota ou é tooltip)
        if state.unready is not None and not _differs(current, state.unready):
            # o mesmo quadro parado que já não passou no teste de ícones (tooltip parado)
            self._wait(now, "tooltip" if state.unready_hidden else "icons_not_ready", state.unready_hidden)
            return
        report = art_report(frame)
        read_signature = state.read_signature
        changed = changed_set(current, read_signature) if read_signature is not None else None
        covered = covered_read.covered_cells(frame, state.read_busy, report.missing, changed)
        if covered and self._covered_read(frame, current, covered, now):
            return  # mouse parado num item: lido (as cobertas da última leitura) ou recusado e anotado
        if covered or not report.ready:
            # Ícone chegando, tooltip ou cursor: nunca vira base nem apaga uma mudança anotada.
            # Diferença fora das células sem arte é mudança não confirmada (fechar = base suja).
            hidden = tuple(sorted(covered))
            state.unready, state.unready_hidden, state.unread_sight = current, hidden, True
            self._wait(now, "tooltip" if hidden else "icons_not_ready", report.missing or hidden)
            if changed is None or changed - covered:
                state.last_frame, state.last_stable, state.last_sig = frame, False, current
            elif state.last_sig is not None and not _differs(state.last_sig, current):
                state.last_frame, state.hand_jump = None, False  # o anotado era só este tooltip
            if state.jump_from is not None:
                if _differs(current, state.jump_from, covered | state.jump_hidden):
                    self._moved("moved")
                state.jump_from = None
            return
        state.unready = None
        state.last_frame, state.last_stable = frame, True
        if state.jump_from is not None:
            if _differs(current, state.jump_from, state.jump_hidden):
                self._moved("moved", read_follows=True)
            state.jump_from = None
        flat = state.previous_flat
        if state.steady is not None and _differs(current, state.steady) and (
                not state.steady_flat or state.steady_flat == flat):
            self._moved("moved", read_follows=True)
        state.steady, state.steady_flat = current, flat
        again = state.partial is not None and not _differs(current, state.partial)
        if again and now - state.last_read < PASSIVE_MIN_READ_GAP:
            return  # parcial lida há pouco: relê a mesma grade uma vez depois do intervalo
        self._passive_read(frame, current, now)

    def _passive_read(self, frame: np.ndarray, current: np.ndarray, now: float) -> None:
        state = self._passive
        result, extras, ms = self._read_grid(frame)
        quality = self._assess(frame, result)
        again = state.partial is not None and not _differs(current, state.partial)
        state.last_read, state.last_frame, state.hand_jump, state.touched = now, None, False, frozenset()
        art = cell_art(frame)  # o tingido das ocupadas aparece mesmo sem a arte
        state.read_busy = frozenset(art)
        state.unread_sight = not quality.complete
        if quality.complete or again:
            state.signature, state.partial = current, None
            state.read_signature = current
            state.read_art = art
            state.read_pieces = self._pieces(result)
        else:
            state.partial = current  # sem a signature: relê esta grade uma vez
        if quality.complete:
            self._first_sight(frame, result)
        self._snapshot(result, "passiva", extras, ms, frame, quality)

    def _passive_closed(self, now: float, reason: str = "close_unread") -> None:
        """Fechou/saiu: quadro parado não lido é lido; parado e ilegível suja; mexendo só se de mão."""
        state = self._passive
        frame, confirmed, hand = state.last_frame, state.last_stable, state.hand_jump
        state.fade_since = None
        state.last_frame, state.jump_from, state.hand_jump = None, None, False
        if frame is None:
            if hand:  # mexida de mão sem a imagem parar depois: o que ficou na bolsa não foi lido
                self._moved({"close_unread": "close_jump", "leave_hideout": "leave_jump"}.get(reason, reason))
        elif confirmed and art_report(frame).ready:
            self._passive_read(frame, signature(frame), now)
        else:
            self._base_dirty(reason)
        if state.unread_sight:  # a abertura acabou sem leitura completa do que ficou à vista
            state.unread_sight = False
            self._return_unproven(reason)

    def _moved(self, reason: str, read_follows: bool = False) -> None:
        """Mexeu à vista: com volta pendente, ela não se resolve mais; sem, só a base deixa de valer."""
        if self.tracker.pending:
            self.tracker.inventory_moved()
            self._track_base(reason)
        elif not read_follows:
            self._base_dirty(reason)

    def _leave_hideout(self) -> None:  # saindo do Hideout com o inventário aberto: igual a fechar
        try:
            self._passive_closed(time.monotonic(), "leave_hideout")
        except (ScreenShotError, ValueError, OSError):
            self._base_dirty("read_error")  # havia quadro parado diferente e a leitura falhou
        self._passive.previous = self._passive.steady = self._passive.jump_from = None

    def _base_dirty(self, reason: str, shown: str = status.NO_BASE) -> None:
        """A base deixou de valer sem leitura: publica `pending` (motivo `shown`) antes de entrar."""
        if self.tracker.last_inventory_fresh:
            self.tracker.inventory_changed()
            self._set_capture("pending", _now(), reason=shown)
        elif shown != status.NO_BASE and (self.capture_status or {}).get("reason") != shown:
            self._set_capture("pending", _now(), reason=shown)
        self._track_base(reason)

    def _track_base(self, reason: str | None) -> None:
        """Linha `event=dirty` (com o motivo) ou `event=base_clean` no capture_log a cada troca."""
        fresh = self.tracker.last_inventory_fresh
        if fresh == self.__dict__.get("_base_fresh_logged", False):
            return
        self._base_fresh_logged = fresh
        self._log_attempt(status.base_event(_now(), fresh, None if fresh else reason, self.tracker))

    def _snapshot(self, result: SnapshotResult, source: str, extras: Inventory, ms: float,
                  frame: np.ndarray | None = None, quality: Assessment | None = None, capture=None,
                  inventory: Inventory | None = None, pieces: list | None = None) -> None:
        # `pieces`: as peças com posição de `inventory` composto; sem elas os únicos não casam por contorno.
        if inventory is None:  # soma: uma moeda do app pode aparecer nas duas leituras
            inventory, pieces = merge(inventory_from(result), extras), self._pieces(result)
        inventory = self.community.pricing.reprice(inventory)  # modo comunitário: valor usado por item
        quality = quality or (self._assess(frame, result) if frame is not None else Assessment(Quality.COMPLETE))
        names = ", ".join(f"{k} x{s.quantity}" for k, s in extras.items()) or "nenhum"
        unread = quality.uncertain + quality.blank  # equipamento comum não conta
        self.log(
            f"Leitura {source} ({quality.quality.value}): {len(result.items)} itens, {unread} não reconhecidos, "
            f"{value_of(inventory):.2f} div | únicos e extras: {names} ({ms:.0f} ms)",
            show=False,
        )
        at = _now()
        tracker = self.tracker
        pending = tracker.pending
        unproven = pending and not tracker.return_provable and tracker.entry_base_at is not None
        quantities = return_view.pending_quantities(pieces or [])
        # Leitura parcial não é gravada para conferência: não pode virar base escolhida à mão.
        read_id = (self._record_read(frame, result, inventory, source, at, skip=self._skip_cells(), quantities=quantities)
                   if frame is not None and quality.complete else None)
        view, lost, parts, view_pieces = None, False, getattr(self, "_return_image", None), []
        items, others = getattr(self, "_last_value_items", ()), getattr(self, "_last_others", None)
        if source == "volta" and not quality.complete and frame is not None:  # o que a imagem permite
            self._return_image = (frame, result, items, others, inventory)
        elif parts is not None and pending and quality.complete:
            image = return_view.return_image(*parts)
            view, lost = return_view.confirm(image, result, items, others, inventory)
            view_pieces = return_view.view_pieces(image, return_view.pieces(*parts[1:4]), pieces or [])
        loot = tracker.snapshot(inventory, at, ref=read_id, complete=quality.complete, return_view=view,
                                return_lost=lost, spots=unique_spots(pieces or ()), return_spots=unique_spots(view_pieces),
                                pending_quantities=quantities, return_quantities=return_view.pending_quantities(view_pieces),
                                pending_cells=return_view.pending_cells(pieces or []),
                                return_pending_cells=return_view.pending_cells(view_pieces))
        if not tracker.pending:
            self._return_image = None
        self._track_base(None if quality.complete else "partial_read")
        back = tracker.last_return
        trigger = "return" if source == "volta" else "passive"
        reason = None if quality.complete else status.partial_reason(
            quality, unique_reader_off=bool(self.unique_reader_error))
        if back is not None and loot is None:
            reason = status.RETURN_MISMATCH if lost else status.RETURN_UNPROVEN if unproven else status.NO_BASE
        self._log_attempt(status.attempt_record(
            at, trigger, capture=capture, grid=frame.shape[:2] if frame is not None else None, read_ms=ms,
            items=len(inventory), assessment=quality, base_id=back.base_ref if back else None,
            base_at=back.base_at if back else None, gained=len(loot) if loot is not None else None, reason=reason))
        if quality.complete:
            tracker.free_cells, tracker.free_cells_at = free_cells(result), at
        self._after_read(read_id)  # a ligação da leitura e o loot do mapa entram juntos no banco
        self._persist()
        run = back.run if back is not None else tracker.current  # a volta pode fechar o mapa (league_return.py)
        if loot is not None and run:
            self.emit(self._revelation(run, loot))
        # Depois da revelação: o overlay usa o state anterior como "antes" da animação do lucro.
        uncertain = quality.uncertain + quality.blank
        if not quality.complete:
            self._set_capture("pending", at, items=len(inventory), uncertain=uncertain, reason=reason,
                              base_at=tracker.entry_base_at if pending else None)
        elif back is not None and loot is not None:
            self._set_capture("done", at, items=len(inventory), gained=len(loot), uncertain=uncertain,
                              base_at=back.base_at)
        else:  # leitura completa: a base vale (o motivo diz se a entrada fechou sem loot)
            self._set_capture("base", at, items=len(inventory), uncertain=uncertain, base_at=at, reason=reason)
