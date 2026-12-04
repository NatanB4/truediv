import { language, t } from './i18n/index.js';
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
      return value
        .split(',')
        .map((feed) => parameterLabel(feed.trim(), feedLabels, legacyFeeds))
        .join(language.value === 'ja' ? '、' : ', ');
    }
    if (name === 'unit') return value.trim() ? ` ${value.trim()}` : '';
    if (name === 'at' && /^\d{4}-\d{2}-\d{2}T/.test(value)) return date(value, backupTime).replace(',', '') || value;
    // Compatibilidade com os tetos já formatados pelos motores anteriores.
    if (name === 'limit' && /^\d{1,3}(?:\.\d{3})+$/.test(value)) return number(Number(value.replaceAll('.', '')));
  }
  if (!Number.isFinite(value)) return value;
  const formatted = number(value, { maximumFractionDigits: 20 });
  // Os moldes legados pt-BR já trazem a unidade.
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
  if (code === 'engine.loot.excluded' || code === 'engine.loot.restored') {
    values.name = itemLabel({ id: event.item_id ?? event.undo?.item_id, name: values.name });
  }
  return t(code, values);
}

// O que a dashboard diz e decide sobre o motor parado. Só funções puras, testadas por propriedade em
// tools/engine_exit_test.mjs: mudar a redação, os rótulos ou a marcação não quebra teste. O overlay não tem botão e usa o
// texto do supervisor (electron/engine-supervisor.cjs, MESSAGES). `state`: o que sai de engineMessageStep.

// Rótulos: os mesmos no botão e na frase que cita o botão.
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
// Conselhos que só valem depois que o supervisor desistiu, sempre depois do botão.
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

// Motor parado de vez (desistiu ou banco que não abre): nada está a caminho, e "Carregando…" seria falso.
export const engineDown = (state) => Boolean(state.gaveUp || state.dbProblem);

export const engineStartingText = () => t('engineUi.status.preparingEngine');

export function trackingStatus(live, problem) {
  if (problem) return problem.title;
  if (!live.alive) return engineStartingText();
  return (
    { map: t('engineUi.status.map'), hideout: t('engineUi.status.hideout'), loading: t('engineUi.status.loading') }[live.location] ||
    t('engineUi.status.tracking')
  );
}

// Faixa da dashboard. `problem`: o de engineProblem (nunca null aqui).
export function problemText(problem, state) {
  if (problem.kind === 'log') return t('engineUi.status.figuresPausedUntilLogAvailable', { detail: problem.detail });
  return problem.kind === 'stopped' && state.gaveUp ? gaveUpText(state) : problem.detail;
}

export const ENGINE_WAIT = 'engineWait'; // provide/inject: (texto de espera) => texto a mostrar
export const waitText = (state, loading) => (engineDown(state) ? t('engineUi.status.dataEngineStopped') : loading);
// Rodapé: a última linha do supervisor repete, sem botão, o que a faixa já diz.
export const footerText = (state, event) => (engineDown(state) ? '' : engineMessageText(event));

// O guia do Breu: uma coisa pedindo atenção por vez, e o balão nunca por cima da mensagem do motor parado de vez.
export function guideAllowed({ prompt, receipt, opening, logBlocking, checkBlocking, running, state }) {
  if (prompt || receipt || opening || logBlocking || engineDown(state)) return false;
  return running || !checkBlocking;
}

function sessionPromptText(state) {
  if (state.ready) return '';
  if (state.dbProblem)
    return t('engineUi.status.leavePromptClick', { value1: state.detail || t('engineUi.status.truedivDatabaseWonTOpen'), leave: LABELS.leave });
  if (state.gaveUp) return gaveUpText(state);
  if (state.reason === 'busy') return t('engineUi.status.chooseEngineResponds', { detail: state.detail });
  if (state.status === 'stopped') return t('engineUi.status.engineRestartingChooseResponds');
  return t('engineUi.status.engineComingBackChooseResponds');
}

// Pergunta da sessão: o aviso e cada botão. Só um motor que já mandou um `state` recebe resposta; antes disso, o botão
// principal e o Esc saem da pergunta sem responder (ela volta no próximo `state`). `waiting`: resposta já enviada.
export function sessionPromptView(state, { waiting = false, restarting = false } = {}) {
  const proceed = state.ready ? { action: 'continue', label: LABELS.proceed, locked: waiting } : { action: 'dismiss', label: LABELS.leave, locked: false };
  return {
    text: sessionPromptText(state),
    proceed,
    fresh: { label: LABELS.fresh, locked: !state.ready || waiting },
    retry: state.gaveUp ? { label: restarting ? LABELS.retrying : LABELS.retry, locked: restarting } : null,
  };
}
