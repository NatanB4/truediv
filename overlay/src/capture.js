import { clock } from './format.js';
import { t } from './i18n/index.js';
// Inventory capture status (engine: state.capture), in short text for the overlay and
// dashboard. Phases: base (inventory read in Hideout), reading (reading the return), waiting (return
// waiting for game focus), done (return read), failed (read failed: reason and next step),
// pending (entry without a read), and map (baseline for the current entry).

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

// Failure reason → what happened and what the player should do. Unknown code: use the engine's text.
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
    return [t('overlay.capture.inventoryGridUnavailable'), t('overlay.capture.openInventoryHideout')];
  },
  get no_icons() {
    return [t('overlay.capture.inventoryCaptureIncomplete'), t('overlay.capture.openInventoryHideout')];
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
  get item_art_reload() {
    return [t('overlay.capture.newItemArtDownloaded'), t('overlay.capture.openInventoryForFreshReading')];
  },
  get base_lost_on_restart() {
    return [t('overlay.capture.previousBaselineUnavailableAfterRestart'), ''];
  },
  get return_mismatch() {
    return [t('overlay.capture.returnCaptureDidnTMatchFollowing'), t('overlay.capture.keepInventoryStillReturningMap')];
  },
  get return_unproven() {
    return [t('overlay.capture.returnItemsUnconfirmed'), t('overlay.capture.keepInventoryStillReturningMap')];
  },
  get relog_return() {
    return [t('overlay.capture.relogReturn'), t('overlay.capture.relogReturnDetail')];
  },
  get relog_abandoned() {
    return [t('overlay.capture.relogAbandoned'), t('overlay.capture.relogAbandonedHint')];
  },
  get unclassified_transition() {
    return [t('overlay.capture.returnPassedThroughUnclassifiedArea'), ''];
  },
  get mouse_over_items() {
    return [t('overlay.capture.tooltipCoveredCells'), t('overlay.capture.leaveInventoryStillSMoveMouse')];
  },
  get tooltip_covered() {
    return [t('overlay.capture.tooltipCoveredCells'), t('overlay.capture.tooltipReadAction')];
  },
  get tooltip_partial() {
    return REASONS.tooltip_covered;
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

// Is a return awaiting a read? Only the engine's `return_pending` answers (absent means no).
export const returnPending = (capture) => capture?.return_pending === true;
export const hasTooltipReason = (capture) => ['tooltip_covered', 'tooltip_partial'].includes(capture?.reason);

const tooltipSummary = (capture) => t(capture.reason === 'tooltip_partial' ? 'overlay.capture.tooltipPartial' : 'overlay.capture.tooltipReturnUnread');

export function reasonOf(capture) {
  const known = REASONS[capture?.reason];
  if (known) return { what: known[0], todo: known[1] };
  return { what: capture?.reason || t('overlay.capture.unknownReason'), todo: t('overlay.capture.openInventoryHideout') };
}

// { tone, text, short, action, detail }: tone = quiet (gray), busy (reading), good (green),
// warn (amber), or bad (red). `short` fits the minimal bar and dashboard chip (≤ 24
// characters for calm tones; failures and pending reads show the action in place of the reason).
// `stale` is run history. The `map` phase describes the baseline for the current entry.
export function captureView(capture, { stale = false } = {}) {
  if (!capture?.phase) return null;
  const items = count(capture.items);
  const uncertain = count(capture.uncertain);
  const unsure = uncertain ? ` · ${t('overlay.capture.uncertainCount', { count: uncertain })}` : '';
  if (capture.reason === 'relog_abandoned') {
    const { what, todo } = reasonOf(capture);
    return { tone: 'bad', text: what, short: what, action: todo, detail: `${what} · ${todo}` };
  }
  if (capture.reason === 'item_art_reload' && (capture.phase === 'pending' || capture.phase === 'map')) {
    const { what, todo } = reasonOf(capture);
    const detail = capture.phase === 'map' ? `${what} ${t('overlay.capture.lootEntryBeExcludedAutomaticTotal')} ${todo}` : `${what} ${todo}`;
    return { tone: 'warn', text: what, short: t('overlay.capture.openInventoryHideout'), action: todo, detail };
  }
  if (capture.phase === 'map') {
    if (capture.reason === 'base_lost_on_restart') {
      const text = t('overlay.capture.baseUnavailableAfterRestart');
      return { tone: 'warn', text, short: text, detail: t('overlay.capture.lootEntryBeExcludedAutomaticTotal') };
    }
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
    // No timeout or keypress: read when the game regains focus (or the player opens the inventory).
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
  if (capture.phase === 'pending' && hasTooltipReason(capture) && (!returnPending(capture) || capture.reason === 'tooltip_partial')) {
    const text = tooltipSummary(capture);
    if (!returnPending(capture)) {
      return { tone: 'warn', text, short: text, detail: t('overlay.capture.tooltipProfitRemainsPartial') };
    }
    const { what, todo } = reasonOf(capture);
    return {
      tone: 'warn',
      text,
      short: text,
      action: todo,
      detail: t('overlay.capture.tooltipProfitPartial', { what, todo }),
    };
  }
  if (capture.phase === 'pending' && capture.reason === 'mouse_over_items' && !returnPending(capture)) {
    // The tooltip covers cells that changed: the baseline can only be confirmed with the mouse off the items.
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
    // Only the baseline was dirty (item on cursor, moving, or under the tooltip): nothing has been lost yet.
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
    if (capture.reason === 'relog_return') {
      const { what, todo } = reasonOf(capture);
      return { tone: 'warn', text: what, short: what, detail: todo };
    }
    if (capture.reason === 'return_unproven') {
      if (capture.missing_base) {
        const title = t('overlay.capture.returnWithoutBaseline');
        const { what } = reasonOf({ reason: capture.missing_base });
        return { tone: 'warn', text: title, short: title, detail: t('overlay.capture.returnCaptured', { what }) };
      }
      const title = t('overlay.capture.returnUnprovenTitle');
      return { tone: 'warn', text: title, short: title, detail: t('overlay.capture.returnUnprovenDetail') };
    }
    if (capture.reason === 'unclassified_transition') {
      const { what } = reasonOf(capture);
      return {
        tone: 'warn',
        text: t('overlay.capture.capturePending', { what }),
        short: t('overlay.capture.unclassifiedArea'),
        detail: t('overlay.capture.unclassifiedAreaPendingDetail'),
      };
    }
    if (capture.reason) {
      const { what, todo } = reasonOf(capture);
      return {
        tone: 'warn',
        text: t('overlay.capture.capturePending', { what }),
        short: capture.reason === 'tooltip_covered' ? t('overlay.capture.tooltipPendingMoveMouse') : t('overlay.capture.yetCapturedOpenInventory'),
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
    if (hasTooltipReason(capture)) {
      return {
        tone: 'warn',
        text: t('overlay.capture.nextMap2', { fresh: BASE_LABEL.fresh }),
        short: tooltipSummary(capture),
        detail: t('overlay.capture.tooltipProfitRemainsPartial'),
      };
    }
    // New baseline, but the previous return was omitted (no baseline or unverified): warn while still showing the baseline.
    const previous = ['no_base', 'base_lost_on_restart', 'return_mismatch', 'return_unproven', 'unclassified_transition'].includes(capture.reason);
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

// The overlay shows read status only for a problem, pending read, old baseline, or wait for focus.
export function captureAlert(capture, options) {
  const view = captureView(capture, options);
  return Boolean(view && (['warn', 'bad'].includes(view.tone) || capture?.phase === 'waiting'));
}
