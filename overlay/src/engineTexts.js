// O que a dashboard diz e decide sobre o motor parado. Só funções puras, testadas por propriedade em
// tools/engine_exit_test.mjs: mudar a redação, os rótulos ou a marcação não quebra teste. O overlay não tem botão e usa o
// texto do supervisor (electron/engine-supervisor.cjs, MESSAGES). `state`: o que sai de engineMessageStep.

// Rótulos: os mesmos no botão e na frase que cita o botão.
export const LABELS = {
  retry: 'Tentar de novo',
  retrying: 'Reiniciando…',
  leave: 'Agora não',
  proceed: 'Continuar',
  fresh: 'Começar nova sessão',
};
// Conselhos que só valem depois que o supervisor desistiu, sempre depois do botão.
export const ADVICE = {
  antivirus: 'confira se o antivírus bloqueou o arquivo',
  reopen: 'feche e abra o TrueDiv',
  reinstall: 'reinstale o TrueDiv',
};

const tryFirst = `Clique em ${LABELS.retry}; se continuar,`;
const GAVE_UP = {
  start: `Não foi possível iniciar o motor. ${tryFirst} ${ADVICE.antivirus} ou ${ADVICE.reinstall}.`,
  crash: `O motor parou várias vezes seguidas. ${tryFirst} ${ADVICE.reopen} e, se nem assim, ${ADVICE.reinstall}.`,
};
const GAVE_UP_OTHER = `O motor parou. ${tryFirst} ${ADVICE.reopen}.`;
const gaveUpText = (state) => GAVE_UP[state.reason] || GAVE_UP_OTHER;

// Motor parado de vez (desistiu ou banco que não abre): nada está a caminho, e "Carregando…" seria falso.
export const engineDown = (state) => Boolean(state.gaveUp || state.dbProblem);

export const ENGINE_STARTING_TEXT = 'Preparando o motor…';

export function trackingStatus(live, problem) {
  if (problem) return problem.title;
  if (!live.alive) return ENGINE_STARTING_TEXT;
  return { map: 'No mapa', hideout: 'No Hideout', loading: 'Carregando' }[live.location] || 'Registrando';
}

// Faixa da dashboard. `problem`: o de engineProblem (nunca null aqui).
export function problemText(problem, state) {
  if (problem.kind === 'log') return `Os números estão parados até o log voltar. ${problem.detail}`;
  return problem.kind === 'stopped' && state.gaveUp ? gaveUpText(state) : problem.detail;
}

export const ENGINE_WAIT = 'engineWait'; // provide/inject: (texto de espera) => texto a mostrar
export const waitText = (state, loading) => (engineDown(state) ? 'Sem dados: o motor está parado.' : loading);
// Rodapé: a última linha do supervisor repete, sem botão, o que a faixa já diz.
export const footerText = (state, message) => (engineDown(state) ? '' : message);

// O guia do Breu: uma coisa pedindo atenção por vez, e o balão nunca por cima da mensagem do motor parado de vez.
export function guideAllowed({ prompt, receipt, opening, logBlocking, checkBlocking, running, state }) {
  if (prompt || receipt || opening || logBlocking || engineDown(state)) return false;
  return running || !checkBlocking;
}

function sessionPromptText(state) {
  if (state.ready) return '';
  if (state.dbProblem) return `${state.detail || 'O banco do TrueDiv não abre.'} Para sair desta pergunta, clique em ${LABELS.leave}.`;
  if (state.gaveUp) return gaveUpText(state);
  if (state.reason === 'busy') return `${state.detail} A escolha volta quando ele responder.`;
  if (state.status === 'stopped') return 'O motor está reiniciando. A escolha volta quando ele responder.';
  return 'O motor está voltando. A escolha volta quando ele responder.';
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
