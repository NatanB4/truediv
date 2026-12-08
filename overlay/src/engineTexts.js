import { language, t } from './i18n/index.js';
import { languageRegistry } from './i18n/languages.js';
import ptBR from './i18n/pt-BR/engine.js';
import { date, number } from './format.js';
import { itemLabel } from './itemLabels.js';

const costFields = {
  price: 'engineParam.field.price',
  quantity: 'engineParam.field.quantity',
  uses: 'engineParam.field.uses',
};
const legacyFields = { preço: 'price', quantidade: 'quantity', usos: 'uses' };
const feedLabels = { ninja: 'engineParam.feed.ninja', community: 'engineParam.feed.community' };
const legacyFeeds = { 'poe.ninja': 'ninja', comunitário: 'community' };
const backupTime = { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' };

function parameterLabel(value, labels, aliases) {
  const id = Object.hasOwn(aliases, value) ? aliases[value] : value;
  return Object.hasOwn(labels, id) ? t(labels[id]) : value;
}

function engineParameter(code, name, value) {
  if (typeof value === 'string') {
    if (name === 'field') return parameterLabel(value, costFields, legacyFields);
    if (name === 'feeds') {
      const separator = languageRegistry.find(({ code }) => code === language.value)?.feedSeparator ?? ', ';
      return value
        .split(',')
        .map((feed) => parameterLabel(feed.trim(), feedLabels, legacyFeeds))
        .join(separator);
    }
    if (name === 'unit') return value.trim() ? ` ${value.trim()}` : '';
    if (name === 'at' && /^\d{4}-\d{2}-\d{2}T/.test(value)) return date(value, backupTime).replace(',', '') || value;
    // Compatibility with limits already formatted by earlier engines.
    if (name === 'limit' && /^\d{1,3}(?:\.\d{3})+$/.test(value)) return number(Number(value.replaceAll('.', '')));
  }
  if (!Number.isFinite(value)) return value;
  const formatted = number(value, { maximumFractionDigits: 20 });
  // Legacy pt-BR templates already include the unit.
  if (language.value !== 'pt-BR') {
    if (code === 'engine.price.cooldown' && name === 'wait') return t('common.duration.seconds', { seconds: formatted });
    if (code === 'engine.community.rate_limited_wait' && name === 'minutes') return t('common.duration.minutes', { minutes: formatted });
  }
  return formatted;
}

export function engineMessageText(event) {
  if (typeof event === 'string') return event;
  if (!event) return '';
  const { code, params, message } = event;
  if (!Object.hasOwn(ptBR, code)) return typeof message === 'string' ? message : '';
  const values = Object.fromEntries(Object.entries(params ?? {}).map(([name, value]) => [name, engineParameter(code, name, value)]));
  if (code === 'engine.cost.price_limit') values.unit ??= ' div'; // Older engines only sent this code for a limit in div.
  if (code === 'engine.loot.excluded' || code === 'engine.loot.restored') {
    values.name = itemLabel({ id: event.item_id ?? event.undo?.item_id, name: values.name });
  }
  return t(code, values);
}

// What the dashboard says and decides when the engine stops. Pure functions only, property-tested in
// tools/engine_exit_test.mjs: changing wording, labels, or markup does not break tests. The overlay has no button and uses the
// supervisor text (electron/engine-supervisor.cjs, MESSAGES). `state`: the output of engineMessageStep.

// Labels: the same on the button and in the sentence referring to it.
export const LABELS = {
  get retry() {
    return t('engineUi.status.try');
  },
  get retrying() {
    return t('engineUi.status.restarting');
  },
  get leave() {
    return t('engineUi.status.now');
  },
  get proceed() {
    return t('dashboard.sessionPrompt.continue');
  },
  get fresh() {
    return t('engineUi.status.startNewSession');
  },
};
// Advice that applies only after the supervisor gives up, always after the button.
export const ADVICE = {
  get antivirus() {
    return t('engineUi.status.checkAntivirusBlockedFile');
  },
  get reopen() {
    return t('engineUi.status.closeReopenTruediv');
  },
  get reinstall() {
    return t('engineUi.status.reinstallTruediv');
  },
};

const tryFirst = () => t('engineUi.status.clickIssueContinues', { retry: LABELS.retry });
const GAVE_UP = {
  get start() {
    return t('engineUi.status.couldStartEngine', { tryFirst: tryFirst(), antivirus: ADVICE.antivirus, reinstall: ADVICE.reinstall });
  },
  get crash() {
    return t('engineUi.status.engineStoppedSeveralTimesRowStill', { tryFirst: tryFirst(), reopen: ADVICE.reopen, reinstall: ADVICE.reinstall });
  },
};
const gaveUpOther = () => t('engineUi.status.engineStopped', { tryFirst: tryFirst(), reopen: ADVICE.reopen });
const gaveUpText = (state) => GAVE_UP[state.reason] || gaveUpOther();

// Engine stopped for good (gave up or the database will not open): nothing is on its way, so "Loading…" would be false.
export const engineDown = (state) => Boolean(state.gaveUp || state.dbProblem || state.reason === 'media');

export const engineStartingText = () => t('engineUi.status.preparingEngine');

export function trackingStatus(live, problem) {
  if (problem) return problem.title;
  if (!live.alive) return engineStartingText();
  return (
    { map: t('engineUi.status.map'), hideout: t('engineUi.status.hideout'), loading: t('engineUi.status.loading') }[live.location] ||
    t('engineUi.status.tracking')
  );
}

// Dashboard banner. `problem`: the one from engineProblem (never null here).
export function problemText(problem, state) {
  if (problem.kind === 'log') return t('engineUi.status.figuresPausedUntilLogAvailable', { detail: problem.detail });
  return problem.kind === 'stopped' && state.gaveUp ? gaveUpText(state) : problem.detail;
}

export const ENGINE_WAIT = 'engineWait'; // provide/inject: (waiting text) => text to show
export const waitText = (state, loading) => (engineDown(state) ? t('engineUi.status.dataEngineStopped') : loading);
// Footer: the supervisor's latest line repeats what the banner already says, without a button.
export const footerText = (state, event) => (engineDown(state) ? '' : engineMessageText(event));

// Breu's guide: one thing asking for attention at a time, and never put the bubble over the permanent engine stop message.
export function guideAllowed({ prompt, receipt, opening, logBlocking, checkBlocking, running, state }) {
  if (prompt || receipt || opening || logBlocking || engineDown(state)) return false;
  return running || !checkBlocking;
}

function sessionPromptText(state) {
  if (state.ready) return '';
  if (state.dbProblem)
    return t('engineUi.status.leavePromptClick', { value1: state.detail || t('engineUi.status.truedivDatabaseWonTOpen'), leave: LABELS.leave });
  if (state.reason === 'media') return state.detail;
  if (state.gaveUp) return gaveUpText(state);
  if (state.reason === 'busy') return t('engineUi.status.chooseEngineResponds', { detail: state.detail });
  if (state.status === 'stopped') return t('engineUi.status.engineRestartingChooseResponds');
  return t('engineUi.status.engineComingBackChooseResponds');
}

// Session prompt: the notice and each button. Only an engine that already sent a `state` receives an answer; before that, the primary
// button and Esc leave the prompt without answering (it returns on the next `state`). `waiting`: answer already sent.
export function sessionPromptView(state, { waiting = false, restarting = false } = {}) {
  const proceed = state.ready ? { action: 'continue', label: LABELS.proceed, locked: waiting } : { action: 'dismiss', label: LABELS.leave, locked: false };
  return {
    text: sessionPromptText(state),
    proceed,
    fresh: { label: LABELS.fresh, locked: !state.ready || waiting },
    retry: state.gaveUp ? { label: restarting ? LABELS.retrying : LABELS.retry, locked: restarting } : null,
  };
}
