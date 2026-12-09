import { date } from './format.js';
import { t } from './i18n/index.js';
import { engineMessageText } from './engineTexts.js';
import { categoryLabel } from './itemLabels.js';
// Engine state for the overlay and dashboard (L16) and startup check items (W6).
// Pure functions only: components pass in the engine state, time, and measurements from the main process.
import { keyRiskText } from './keyRisk.js';

// No `state` for this long means the engine stalled or crashed without notice: on-screen figures go stale.
export const STALE_MS = 5000;
// A quote older than a day triggers a warning in the check.
export const OLD_QUOTE_MS = 24 * 3600 * 1000;

const LOG_PROBLEM = {
  get missing() {
    return t('engineUi.health.clientTxtFound');
  },
  get denied() {
    return t('engineUi.health.clientTxtLocked');
  },
  get error() {
    return t('engineUi.health.clientTxtInaccessible');
  },
  get waiting() {
    return t('engineUi.health.openingClientTxt');
  },
};

const DB_WAIT_TITLE = {
  busy: 'engineUi.health.databaseUse',
  full: 'engineUi.health.diskFull',
  unavailable: 'engineUi.health.databaseUnavailable',
};

// Issue invalidating the on-screen figures, or null. `live`: engine state with `alive`, `health`;
// `engineStatus`: latest engine_status from the main process; `engineDetail`: its message (an engine that
// fails to start or gives up restarting tells the player what to do); `lastStateAt`: ms of the latest state.
export function engineProblem(
  { alive, health, engineStatus, engineReason, engineDetail, dbWait, dbBusy, lastStateAt, restartPending, silent },
  now = Date.now(),
) {
  if (engineStatus === 'stopped')
    return {
      kind: 'stopped',
      title: t('engineUi.health.engineStopped'),
      detail: engineDetail || t('engineUi.health.restartingEngine'),
      ...(engineReason === 'media' && { showDetail: true }),
    };
  if (dbWait) return dbWait;
  if (restartPending) return { kind: 'stopped', title: t('engineUi.health.engineStopped'), detail: t('engineUi.health.restartingEngine') };
  if (silent || (alive && lastStateAt && now - lastStateAt > STALE_MS)) {
    return {
      kind: 'stale',
      title: t('engineUi.health.engineResponding'),
      detail: `${t('engineUi.health.figuresBelowMayBeOutDate')} ${t('dashboard.recovery.frozenMap')}`,
    };
  }
  if (dbBusy) return { kind: 'db_wait', title: t('engineUi.health.databaseUse'), detail: t('engine.error.db_busy') };
  const log = health?.log;
  if (alive && log && !log.ok) {
    return { kind: 'log', title: LOG_PROBLEM[log.status] || t('engineUi.health.clientTxtInaccessible'), detail: log.path || '' };
  }
  return null;
}

// Exit code for an engine whose database will not open (overlay/electron/engine-supervisor.cjs, DB_PROBLEM_EXIT):
// "Try again" will not resolve it; the message explains what to do.
export const DB_PROBLEM_EXIT = 76;

// An engine_status from the main process applied to the previous state: { next, recovered }. `gaveUp`: stopped without
// a retry scheduled (the supervisor gave up) for a reason other than the database; `restartAt`: ms of the next attempt.
// `seq` is supervisor order: an engine_status older than the screen's changes nothing, and a newer 'running' on top of
// 'running' is another process (planned restart). `ready`: this engine has sent a `state`. `recovered`: a new engine in
// place of one the screen knew.
export function engineStatusStep(previous, message, now) {
  if (message.seq < previous?.seq) return { next: previous, recovered: false };
  const stopped = message.status === 'stopped';
  const otherRun = previous?.status === 'stopped' || (previous?.status === 'running' && message.seq > previous.seq);
  const restartIn = Number.isFinite(message.restart_in) ? message.restart_in : null;
  const code = Number.isFinite(message.code) ? message.code : null;
  const next = {
    status: message.status,
    get detail() {
      if (message.reason === 'media') return t('electron.engineSupervisor.mediaFeaturePack');
      return engineMessageText(message.engineMessage ?? message) || null;
    },
    restartAt: stopped && restartIn !== null ? now + restartIn * 1000 : null,
    code,
    gaveUp: stopped && restartIn === null && code !== DB_PROBLEM_EXIT && message.reason !== 'media',
    dbProblem: stopped && code === DB_PROBLEM_EXIT,
    recovery: stopped && code === DB_PROBLEM_EXIT ? (message.recovery ?? null) : null,
    reason: stopped && typeof message.reason === 'string' ? message.reason : null,
    seq: message.seq,
    ready: !stopped && !otherRun && Boolean(previous?.ready),
    restartPending: !stopped && (previous?.restartPending || (previous?.reason === 'crash' && previous.restartAt !== null)),
    dbWait: !stopped && !otherRun ? (previous?.dbWait ?? null) : null,
  };
  return { next, recovered: !stopped && otherRun };
}

// On-screen engine state before any message.
export const ENGINE_UNKNOWN = {
  status: null,
  detail: null,
  restartAt: null,
  code: null,
  gaveUp: false,
  dbProblem: false,
  reason: null,
  ready: false,
  dbWait: null,
};

// Any engine message applied to the previous state. A `state` means the engine is running only while the screen has no prior
// information: after a stop, only a 'running' engine_status says it is back, never a late `state`.
export function engineMessageStep(previous, message, now) {
  if (message.type === 'engine_status') return engineStatusStep(previous, message, now);
  if (message.type === 'db_wait' && previous.status !== 'stopped') {
    const titleKey = Object.hasOwn(DB_WAIT_TITLE, message.kind) ? DB_WAIT_TITLE[message.kind] : null;
    const dbWait =
      titleKey && engineMessageText(message)
        ? {
            kind: 'db_wait',
            get title() {
              return t(titleKey);
            },
            get detail() {
              return engineMessageText(message);
            },
            matches(log) {
              return message.code && log.code ? message.code === log.code : message.message === log.message;
            },
          }
        : null;
    return { next: { ...previous, dbWait }, recovered: false };
  }
  const answered = message.type === 'state' && previous.status !== 'stopped' && (!previous.ready || previous.dbWait);
  return { next: answered ? { ...previous, status: 'running', ready: true, dbWait: null, restartPending: false } : previous, recovered: false };
}

export function restartLeft(restartAt, now) {
  return restartAt == null ? null : Math.max(0, Math.ceil((restartAt - now) / 1000));
}

function quoteAge(at, now) {
  const time = at ? Date.parse(at) : NaN;
  return Number.isFinite(time) ? now - time : null;
}

// Startup check rows: { id, label, ok (true/false/null = no data), detail, action }.
// `action.kind`: 'choose-log' | 'settings-key' | 'refresh-prices' | 'show-overlay' | 'place-overlay' | null.
// `wait`: the waiting text that applies now (engineTexts.js, waitText): with the engine permanently stopped, nothing is on its way.
export function startupChecks(live, display, now = Date.now(), wait = (text) => text) {
  const health = live?.health || {};
  const log = health.log;
  const rows = [];
  rows.push(
    !log
      ? { id: 'log', label: 'Client.txt', ok: null, detail: wait(t('engineUi.health.waitingEngine')), action: null }
      : log.ok
        ? { id: 'log', label: t('engineUi.health.clientTxtFoundBeingRead'), ok: true, detail: log.path, action: null }
        : {
            id: 'log',
            label: LOG_PROBLEM[log.status] || t('engineUi.health.clientTxtInaccessible'),
            ok: false,
            detail: log.path,
            action: { kind: 'choose-log', label: t('engineUi.health.selectClientTxt') },
          },
  );
  const game = health.game;
  rows.push(
    game?.running
      ? { id: 'game', label: t('engineUi.health.gameDetected'), ok: true, detail: t('engineUi.health.poeClientOpenPid', { pid: game.pid }), action: null }
      : {
          id: 'game',
          label: t('engineUi.health.waitingGame'),
          ok: null, // waiting state (normal when the app opens), rather than an issue
          detail: t('engineUi.health.openPathExileTruedivTracksThrough'),
          action: null,
        },
  );
  const key = health.inventory_key;
  rows.push(
    key?.confirmed
      ? {
          id: 'key',
          label: t('engineUi.health.inventoryKey', { key: key.key }),
          ok: true,
          detail: t('engineUi.health.confirmed'),
          warning: keyRiskText(),
          action: null,
        }
      : {
          id: 'key',
          label: t('engineUi.health.inventoryKeyUnconfirmed'),
          ok: key ? false : null,
          detail: t('engineUi.health.withoutConfirmationTruedivDoesSendKey'),
          warning: keyRiskText(), // before the button that leads to enabling the key
          action: { kind: 'settings-key', label: t('engineUi.health.confirmKey') },
        },
  );
  rows.push(...priceRows(live, health, now));
  if (display) {
    const overlayOk = display.overlay_visible && display.overlay_on_screen;
    rows.push({
      id: 'screen',
      label: overlayOk
        ? t('engineUi.health.overlayScreen')
        : display.overlay_visible
          ? t('engineUi.health.overlayOffScreen')
          : t('engineUi.health.overlayHidden'),
      ok: overlayOk,
      detail: t('engineUi.health.windowsScale', {
        value1: Math.round((display.scale || 1) * 100),
        value2: display.displays > 1 ? ' ' + t('engineUi.health.monitorCount', { count: display.displays }) : '',
      }),
      action: overlayOk
        ? null
        : display.overlay_visible
          ? { kind: 'place-overlay', label: t('engineUi.health.bringScreen') }
          : { kind: 'show-overlay', label: t('engineUi.health.showOverlay') },
    });
  }
  return rows;
}

function priceRows(live, health, now) {
  const prices = live?.prices;
  const offline = Boolean(health.offline);
  // state.league (W7): { id, name, confirmed, ... }. Without it (engine predating W7), use the feed league.
  const chosen = live?.league;
  const league = chosen?.retired ? null : chosen?.name || chosen?.id || prices?.league;
  const unconfirmed = Boolean(chosen && league && chosen.confirmed === false);
  const rows = [
    {
      id: 'league',
      label: !league
        ? t('engineUi.health.leagueSet')
        : unconfirmed
          ? t('engineUi.health.leagueUnconfirmed', { league })
          : t('engineUi.health.leagueLabel', { league }),
      ok: !league ? null : !unconfirmed,
      detail: unconfirmed
        ? t('engineUi.health.confirmLeagueBannerTopDashboard')
        : league
          ? prices?.loaded === false
            ? t('engineUi.health.poeNinjaPricesLeagueYet')
            : t('engineUi.health.pricesComeLeague')
          : chosen || prices
            ? t('engineUi.health.itemsPricesUntilLeagueSet')
            : t('engineUi.health.waitingEngine'),
      action: null,
    },
  ];
  // Dates by category (W7, when provided by the engine); otherwise, the overall poe.ninja date.
  const categories = Array.isArray(prices?.categories) && prices.categories.length ? prices.categories : null;
  const entries = categories
    ? categories.map((c) => ({ id: `price:${c.category}`, name: categoryLabel(c.category, c.label || c.category), at: c.fetched_at }))
    : [{ id: 'price', name: t('engineUi.health.prices'), at: prices?.ninja_at }];
  for (const entry of entries) {
    const age = quoteAge(entry.at, now);
    const old = age === null || age > OLD_QUOTE_MS;
    rows.push({
      id: entry.id,
      label: t('engineUi.health.priceStatus', {
        name: entry.name,
        status: age === null ? t('engineUi.health.date') : old ? t('engineUi.health.oldPrice') : t('engineUi.health.updated'),
      }),
      ok: age === null ? false : !old,
      detail: entry.at
        ? date(entry.at, { year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric', second: 'numeric' })
        : prices?.updates?.ninja === 'awaiting_snapshot'
          ? t('overlay.prices.awaitingSnapshot')
          : t('engineUi.health.priceYet'),
      action:
        old && !offline
          ? { kind: 'refresh-prices', label: t('engineUi.health.updatePrices') }
          : old && prices
            ? { kind: null, label: t(entry.at ? 'engineUi.health.offlineModeUsingCache' : 'engineUi.health.offlineModeNoPrices') }
            : null,
    });
  }
  return rows;
}

// L1: inventory key name from `KeyboardEvent.key` or typed text.
// Same list as the engine (truediv/windows_capture.py): letter, digit, or F1–F12. Esc, Enter, and everything else: null.
export function inventoryKeyName(key) {
  if (typeof key !== 'string') return null;
  const name = key.trim().toUpperCase();
  if (/^[A-Z0-9]$/.test(name)) return name;
  return /^F([1-9]|1[0-2])$/.test(name) ? name : null;
}
