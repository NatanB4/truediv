import { clock } from './format.js';
import { t } from './i18n/index.js';
// Estado da captura do inventário (motor: state.capture), em texto curto para o overlay e a
// dashboard. Fases: base (inventário lido no Hideout), reading (lendo a volta), waiting (volta
// esperando o jogo voltar ao foco), done (volta lida), failed (não leu: motivo e o que fazer) e
// pending (entrada sem leitura) e map (base da entrada atual).

export const BASE_LABEL = {
  get none() {
    return t('overlay.capture.baseline');
  },
  get stale() {
    return t('overlay.capture.oldBaseline');
  },
  get fresh() {
    return t('overlay.capture.baselineCaptured');
  },
};

export function inventoryAlmostFull(state, limit) {
  return (
    state.alive &&
    state.location === 'hideout' &&
    Boolean(state.free_cells_at) &&
    Number.isInteger(state.free_cells) &&
    state.free_cells >= 0 &&
    state.free_cells <= limit
  );
}

// Motivo da falha → o que aconteceu e o que o jogador faz. Código desconhecido: o texto do motor.
export const REASONS = {
  get no_focus() {
    return [t('overlay.capture.gameLostFocus'), t('overlay.capture.openInventoryHideout')];
  },
  get left_hideout() {
    return [t('overlay.capture.leftHideoutBeforeCapture'), t('overlay.capture.openInventoryHideout')];
  },
  get dark_screen() {
    return [t('overlay.capture.screenWentDark'), t('overlay.capture.openInventoryHideout')];
  },
  get key_blocked() {
    return [t('overlay.capture.inventoryKeyWasnTSent'), t('overlay.capture.releaseCtrlShiftAltOpenInventory')];
  },
  get no_key() {
    return [t('overlay.capture.inventoryKeyWasnTConfirmed'), t('overlay.capture.openInventoryHideoutConfirmKeySettings')];
  },
  get grid_timeout() {
    return [t('overlay.capture.inventoryDidnTAppear'), t('overlay.capture.openInventoryIHideout')];
  },
  get no_icons() {
    return [t('overlay.capture.iconsDidnTLoadTime'), t('overlay.capture.openInventoryHideout2')];
  },
  get chat_open() {
    return [t('overlay.capture.chatOpen'), t('overlay.capture.closeChatOpenInventory')];
  },
  get read_error() {
    return [t('overlay.capture.gridCouldnTBeRead'), t('overlay.capture.openInventoryHideout')];
  },
  get blank_cells() {
    return [t('overlay.capture.captureIncomplete'), t('overlay.capture.openInventoryHideout')];
  },
  get unread_items() {
    return [t('overlay.capture.someValuableItemsWerenTRead'), t('overlay.capture.openInventoryHideout')];
  },
  get unique_reader_off() {
    return [t('overlay.capture.uniqueItemReaderUnavailable'), t('overlay.capture.reopenTruedivReinstallProblemPersists')];
  },
  get no_base() {
    return [t('overlay.capture.validInventoryCaptureMadeBeforeMap'), t('overlay.capture.openInventoryHideoutBeforeEntering')];
  },
  get return_mismatch() {
    return [t('overlay.capture.returnCaptureDidnTMatchFollowing'), t('overlay.capture.keepInventoryStillReturningMap')];
  },
  get return_unproven() {
    return [t('overlay.capture.inventoryChangedStayedOpenWithoutPrevious'), t('overlay.capture.returnOpenInventoryLeaveStillS')];
  },
  get mouse_over_items() {
    return [t('overlay.capture.mouseOverItemsChanged'), t('overlay.capture.leaveInventoryStillSMoveMouse')];
  },
  get game_unfocused() {
    return [t('overlay.capture.gameLostFocus'), t('overlay.capture.returnGameHideout')];
  },
  get game_closed() {
    return [t('overlay.capture.gameClosedBeforeCapture'), t('overlay.capture.openInventoryHideoutNextReturn')];
  },
};

const count = (value) => (Array.isArray(value) ? value.length : Number(value) || 0);
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

// Há uma volta esperando leitura? Só o `return_pending` do motor responde (sem ele: não há).
export const returnPending = (capture) => capture?.return_pending === true;

export function reasonOf(capture) {
  const known = REASONS[capture?.reason];
  if (known) return { what: known[0], todo: known[1] };
  return { what: capture?.reason || t('overlay.capture.unknownReason'), todo: t('overlay.capture.openInventoryHideout') };
}

// { tone, text, short, action, detail }: tone = quiet (cinza), busy (lendo), good (verde),
// warn (âmbar) ou bad (vermelho). `short` cabe na barra mínima e no chip da dashboard (≤ 24
// caracteres nos tons calmos; falha e pendência trocam o motivo pela ação).
// `stale` é histórico da run. A fase `map` descreve a base da entrada atual.
export function captureView(capture, { stale = false } = {}) {
  if (!capture?.phase) return null;
  const items = count(capture.items);
  const uncertain = count(capture.uncertain);
  const unsure = uncertain ? ` · ${t('overlay.capture.uncertainCount', { count: uncertain })}` : '';
  if (capture.phase === 'map') {
    if (capture.reason === 'no_base') {
      return {
        tone: 'warn',
        text: t('overlay.capture.map', { none: BASE_LABEL.none }),
        short: t('overlay.capture.openInventoryHideout3', { none: BASE_LABEL.none }),
        action: t('overlay.capture.openInventoryHideoutBeforeNextMap'),
        detail: t('overlay.capture.lootEntryBeExcludedAutomaticTotal'),
      };
    }
    return {
      tone: 'quiet',
      text: t('overlay.capture.map2', { fresh: BASE_LABEL.fresh }),
      short: t('overlay.capture.currentMap', { fresh: BASE_LABEL.fresh }),
      detail: t('overlay.capture.inventoryCapturedHideoutBaselineEntryLoot', { value1: clock(capture.base_at) }),
    };
  }
  if (capture.phase === 'failed') {
    const { what, todo } = reasonOf(capture);
    return {
      tone: 'bad',
      text: t('overlay.capture.returnCaptured', { what }),
      short: t('overlay.capture.capturedOpenInventory'),
      action: todo,
      detail: t('overlay.capture.returnCapturedWhatDo', { what, todo }),
    };
  }
  if (capture.phase === 'waiting') {
    // Sem limite de tempo e sem tecla: lê quando o jogo voltar ao foco (ou o jogador abrir o inventário).
    return {
      tone: 'busy',
      text: t('overlay.capture.returnCaptureWaitingGame'),
      short: t('overlay.capture.waitingGame'),
      action: t('overlay.capture.returnPoeCapture'),
      detail: t('overlay.capture.returnCaptureRunGameRegainsFocus'),
    };
  }
  if (capture.phase === 'pending' && capture.base_lost && !returnPending(capture)) {
    const readerOff = capture.reason === 'unique_reader_off';
    return {
      tone: 'bad',
      text: t('overlay.capture.baselineLost'),
      short: readerOff ? t('overlay.capture.baselineLostReopenTruediv') : t('overlay.capture.baselineLostReopenInventory'),
      action: readerOff ? reasonOf(capture).todo : t('overlay.capture.reopenInventoryBeforeMap'),
      detail: readerOff ? t('overlay.capture.uniqueItemReaderUnavailableReopenTruediv') : t('overlay.capture.reopenInventoryHideoutWaitConfirmationBefore'),
    };
  }
  if (capture.phase === 'pending' && capture.reason === 'no_base') {
    const todo = t('overlay.capture.openInventoryHideoutWaitCapture');
    return {
      tone: 'warn',
      text: t('overlay.capture.nextMap', { none: BASE_LABEL.none }),
      short: t('overlay.capture.openInventory', { none: BASE_LABEL.none }),
      action: todo,
      detail: t('overlay.capture.openInventoryHideoutWaitBaselineConfirmation'),
    };
  }
  if (capture.phase === 'pending' && capture.reason === 'unique_reader_off') {
    const { what, todo } = reasonOf(capture);
    return {
      tone: 'warn',
      text: t('overlay.capture.capturePending', { what }),
      short: t('overlay.capture.reopenTruediv'),
      action: todo,
      detail: t('overlay.capture.capturePendingWhatDo', { what, todo }),
    };
  }
  if (capture.phase === 'pending' && capture.reason === 'mouse_over_items' && !returnPending(capture)) {
    // O tooltip cobre células que mudaram: só dá para confirmar a base com o mouse fora dos itens.
    const { what, todo } = reasonOf(capture);
    return {
      tone: 'warn',
      text: t('overlay.capture.incompleteBaseline', { what }),
      short: t('overlay.capture.incompleteBaselineMoveMouseAwayItems'),
      action: todo,
      detail: t('overlay.capture.incompleteBaselineTooltipCoversCaptureArea', { what, todo }),
    };
  }
  if (capture.phase === 'pending' && ['unread_items', 'blank_cells'].includes(capture.reason) && !returnPending(capture)) {
    // Só a base saiu suja (item no cursor, em movimento ou sob o tooltip): nada se perdeu ainda.
    const n = Math.max(1, uncertain);
    const what = n === 1 ? t('overlay.capture.oneItemWasnTRead') : t('overlay.capture.itemsWerenTRead', { n });
    const todo = t('overlay.capture.leaveInventoryStillSMoveMouse');
    return {
      tone: 'warn',
      text: t('overlay.capture.incompleteBaseline', { what }),
      short: t('overlay.capture.incompleteBaselineKeepStillS'),
      action: todo,
      detail: t('overlay.capture.incompleteBaselineItemCursorMotionUnder', { what, todo }),
    };
  }
  if (capture.phase === 'pending') {
    if (capture.reason) {
      const { what, todo } = reasonOf(capture);
      return {
        tone: 'warn',
        text: t('overlay.capture.capturePending', { what }),
        short: t('overlay.capture.yetCapturedOpenInventory'),
        action: todo,
        detail: t('overlay.capture.capturePendingLootRemainsIncompleteUntil', { what, todo }),
      };
    }
    return {
      tone: 'warn',
      text: t('overlay.capture.returnYetCaptured'),
      short: t('overlay.capture.yetCapturedOpenInventory'),
      action: t('overlay.capture.openInventoryHideout'),
      detail: t('overlay.capture.returnMapHasnTBeenCaptured'),
    };
  }
  if (capture.phase === 'reading') {
    return {
      tone: 'busy',
      text: t('overlay.capture.capturingReturn'),
      short: t('overlay.capture.capturingReturn'),
      detail: t('overlay.capture.capturingInventoryAfterReturningMap'),
    };
  }
  if (stale && capture.phase === 'done') {
    return {
      tone: 'warn',
      text: t('overlay.capture.usedOneEntryMap', { stale: BASE_LABEL.stale }),
      short: t('overlay.capture.previousMap', { stale: BASE_LABEL.stale }),
      detail: t('overlay.capture.oneEntryMapUsedOldBaseline'),
    };
  }
  if (capture.phase === 'done') {
    const gained = count(capture.gained);
    const base = capture.base_at ? t('overlay.capture.baselineEntryCaptured', { value1: clock(capture.base_at) }) : '';
    const nextBase = t('overlay.capture.returnCaptureBaselineNextMap');
    return gained
      ? {
          tone: 'good',
          text: t('overlay.capture.returnCaptured2', { value1: t('common.count.items', { count: gained }), unsure }),
          short: t('overlay.capture.returnCaptured3', { value1: t('common.count.items', { count: gained }) }),
          detail: t('overlay.capture.returnCaptured4', {
            value1: clock(capture.at),
            value2: plural(gained, t('common.newItem'), t('common.newItems')),
            unsure,
            base,
            nextBase,
          }),
        }
      : {
          tone: 'quiet',
          text: t('overlay.capture.returnCapturedDrops', { unsure }),
          short: t('overlay.capture.returnCapturedDrops2'),
          detail: t('overlay.capture.nothingNewInventory', { value1: clock(capture.at), base, nextBase }),
        };
  }
  if (capture.phase === 'base') {
    const at = clock(capture.at || capture.base_at);
    // Base nova, mas a volta anterior ficou de fora (sem base ou não conferida): aviso, sem esconder a base.
    const previous = ['no_base', 'return_mismatch', 'return_unproven'].includes(capture.reason);
    if (previous) {
      const { what } = reasonOf(capture);
      return {
        tone: 'warn',
        text: t('overlay.capture.nextMap2', { fresh: BASE_LABEL.fresh }),
        short: t('overlay.capture.returnWithoutLootCounted', { fresh: BASE_LABEL.fresh }),
        action: t('overlay.capture.lootPreviousEntryExcluded'),
        detail: t('overlay.capture.inventoryCapturedHideoutLootPreviousEntry', { at, what }),
      };
    }
    return {
      tone: 'quiet',
      text: t('overlay.capture.nextMap2', { fresh: BASE_LABEL.fresh }),
      short: t('overlay.capture.nextMap3', { fresh: BASE_LABEL.fresh }),
      detail: t('overlay.capture.inventoryCapturedHideoutLootNextMap', { at, value2: t('common.count.items', { count: items }) }),
    };
  }
  return null;
}

// O overlay só mostra o status da leitura quando há problema, pendência, base antiga ou espera de foco.
export function captureAlert(capture, options) {
  const view = captureView(capture, options);
  return Boolean(view && (['warn', 'bad'].includes(view.tone) || capture?.phase === 'waiting'));
}
