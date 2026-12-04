import { date } from './format.js';
import { t } from './i18n/index.js';
import { engineMessageText } from './engineTexts.js';
import { categoryLabel } from './itemLabels.js';
// Estado do motor para o overlay e a dashboard (L16) e itens da verificação ao abrir (W6).
// Só funções puras: os componentes passam o estado do motor, a hora e o que o processo principal mediu.
import { keyRiskText } from './keyRisk.js';

// Sem `state` por este tempo, o motor travou ou caiu sem avisar: os números na tela ficam velhos.
export const STALE_MS = 5000;
// Cotação com mais de um dia vira aviso na verificação.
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

// Problema que invalida os números na tela, ou null. `live`: estado do motor com `alive`, `health`;
// `engineStatus`: último engine_status do processo principal; `engineDetail`: a mensagem dele (o motor que
// não sobe ou que desistiu de reiniciar diz o que fazer); `lastStateAt`: ms do último state.
export function engineProblem({ alive, health, engineStatus, engineDetail, dbWait, lastStateAt }, now = Date.now()) {
  if (engineStatus === 'stopped')
    return { kind: 'stopped', title: t('engineUi.health.engineStopped'), detail: engineDetail || t('engineUi.health.restartingEngine') };
  if (dbWait) return dbWait;
  if (alive && lastStateAt && now - lastStateAt > STALE_MS) {
    return { kind: 'stale', title: t('engineUi.health.engineResponding'), detail: t('engineUi.health.figuresBelowMayBeOutDate') };
  }
  const log = health?.log;
  if (alive && log && !log.ok) {
    return { kind: 'log', title: LOG_PROBLEM[log.status] || t('engineUi.health.clientTxtInaccessible'), detail: log.path || '' };
  }
  return null;
}

// Código de saída do motor com o banco que não abre (overlay/electron/engine-supervisor.cjs, DB_PROBLEM_EXIT):
// "Tentar de novo" não resolve; a mensagem diz o que fazer.
export const DB_PROBLEM_EXIT = 76;

// Um engine_status do processo principal sobre o estado anterior: { next, recovered }. `gaveUp`: parado sem
// nova tentativa marcada (o supervisor desistiu) e não por causa do banco; `restartAt`: ms da próxima tentativa.
// `seq` é a ordem no supervisor: um engine_status mais velho que o da tela não muda nada, e um 'running' mais novo sobre
// 'running' é outro processo (reinício planejado). `ready`: este motor já mandou um `state`. `recovered`: motor novo no
// lugar de um que a tela conhecia.
export function engineStatusStep(previous, message, now) {
  if (message.seq < previous?.seq) return { next: previous, recovered: false };
  const stopped = message.status === 'stopped';
  const otherRun = previous?.status === 'stopped' || (previous?.status === 'running' && message.seq > previous.seq);
  const restartIn = Number.isFinite(message.restart_in) ? message.restart_in : null;
  const code = Number.isFinite(message.code) ? message.code : null;
  const next = {
    status: message.status,
    get detail() {
      return engineMessageText(message.engineMessage ?? message) || null;
    },
    restartAt: stopped && restartIn !== null ? now + restartIn * 1000 : null,
    code,
    gaveUp: stopped && restartIn === null && code !== DB_PROBLEM_EXIT,
    dbProblem: stopped && code === DB_PROBLEM_EXIT,
    reason: stopped && typeof message.reason === 'string' ? message.reason : null,
    seq: message.seq,
    ready: !stopped && !otherRun && Boolean(previous?.ready),
    dbWait: !stopped && !otherRun ? (previous?.dbWait ?? null) : null,
  };
  return { next, recovered: !stopped && otherRun };
}

// Estado do motor na tela antes de qualquer mensagem.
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

// Uma mensagem qualquer do motor sobre o estado anterior. Um `state` diz que o motor roda só enquanto a tela não sabe de
// nada: depois de uma parada quem diz que ele voltou é o engine_status 'running', nunca um `state` atrasado.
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
  return { next: answered ? { ...previous, status: 'running', ready: true, dbWait: null } : previous, recovered: false };
}

export function restartLeft(restartAt, now) {
  return restartAt == null ? null : Math.max(0, Math.ceil((restartAt - now) / 1000));
}

function quoteAge(at, now) {
  const time = at ? Date.parse(at) : NaN;
  return Number.isFinite(time) ? now - time : null;
}

// Linhas da verificação ao abrir: { id, label, ok (true/false/null = sem dado), detail, action }.
// `action.kind`: 'choose-log' | 'settings-key' | 'refresh-prices' | 'show-overlay' | 'place-overlay' | null.
// `wait`: o texto de espera que vale agora (engineTexts.js, waitText): com o motor parado de vez, nada está a caminho.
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
          ok: null, // estado de espera (o normal ao abrir o app), não problema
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
          warning: keyRiskText(), // antes do botão que leva a ligar a tecla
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
  // state.league (W7): { id, name, confirmed, ... }. Sem ele (motor anterior à W7), a liga do feed.
  const chosen = live?.league;
  const league = chosen?.name || chosen?.id || prices?.league;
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
  // Datas por categoria (W7, quando o motor manda); senão, a data geral do poe.ninja.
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
        : t('engineUi.health.priceYet'),
      action:
        old && !offline
          ? { kind: 'refresh-prices', label: t('engineUi.health.updatePrices') }
          : old
            ? { kind: null, label: t('engineUi.health.offlineModeUsingCache') }
            : null,
    });
  }
  return rows;
}

// L1: nome da tecla do inventário a partir de `KeyboardEvent.key` ou do texto digitado.
// Mesma lista do motor (truediv/windows_capture.py): letra, dígito ou F1–F12. Esc, Enter e o resto: null.
export function inventoryKeyName(key) {
  if (typeof key !== 'string') return null;
  const name = key.trim().toUpperCase();
  if (/^[A-Z0-9]$/.test(name)) return name;
  return /^F([1-9]|1[0-2])$/.test(name) ? name : null;
}
