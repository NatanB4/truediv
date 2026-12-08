// Engine exits: dashboard messages, Breu's guide, and session prompt (shutdown review).
// No test reads `.vue` or hardcodes wording: messages are checked by property, using the constants that compose them.
// Run: node --test tools/engine_exit_test.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { setLanguage } from '../overlay/src/i18n/index.js';
import { createClickGuard } from '../overlay/src/dashboard/clickGuard.js';
import { useSessionPrompt } from '../overlay/src/dashboard/useSessionPrompt.js';
import { ENGINE_UNKNOWN, engineMessageStep, engineProblem, startupChecks } from '../overlay/src/engineHealth.js';
import { ADVICE, LABELS, engineDown, footerText, guideAllowed, problemText, sessionPromptView, trackingStatus, waitText } from '../overlay/src/engineTexts.js';
import { DB_MESSAGE, screen, supervised, giveUp, neverStarts, crashes, ref, DB_PROBLEM_EXIT, MAX_FAILURES, MESSAGES } from './engine_exit_kit.mjs';

// ---------- Message properties ----------

const has = (text, part) => text.includes(part);
const ADVICES = Object.values(ADVICE);
// Only states that will keep trying can promise a retry: supervisor messages for a scheduled attempt and the message for a silent engine.
const PROMISES = [MESSAGES.restarting, MESSAGES.starting, engineProblem({ engineStatus: 'stopped' }).detail];

// The engine stopped for good and there is a button: it comes before any advice, and nothing promises a restart.
function offersButton(text) {
  const button = text.indexOf(LABELS.retry);
  assert.ok(button >= 0, text);
  for (const advice of ADVICES) assert.ok(!has(text, advice) || text.indexOf(advice) > button, text);
  for (const promise of PROMISES) assert.ok(!has(text, promise), text);
}
// Still retrying (in the dashboard or overlay text): no button and no advice to reinstall or change antivirus settings.
function stillTrying(text) {
  assert.ok(!has(text, LABELS.retry) && !has(text, LABELS.leave), text);
  for (const advice of ADVICES) assert.ok(!has(text, advice), text);
  assert.doesNotMatch(text, /reinstal|antiv[ií]rus/i);
}
// The session prompt only mentions a button that exists at that moment.
function citesOnlyWhatExists({ text, proceed, retry }) {
  if (has(text, LABELS.leave)) assert.equal(proceed.label, LABELS.leave, text);
  if (has(text, LABELS.retry)) assert.ok(retry, text);
}

// ---------- Engine that gave up, cannot open the database, or is still trying ----------

test('caiu várias vezes: o botão vem primeiro; fechar e reinstalar, só depois', () => {
  const h = supervised();
  giveUp(h, crashes);
  const { text, engine } = screen(h.sent);
  assert.equal(engine.reason, 'crash');
  offersButton(text);
  assert.ok(has(text, ADVICE.reopen) && has(text, ADVICE.reinstall), text);
});

test('nunca subiu (exe bloqueado ou ausente): o botão primeiro, sem perder antivírus e reinstalar', () => {
  const h = supervised();
  giveUp(h, neverStarts);
  const { text, engine } = screen(h.sent);
  assert.equal(engine.reason, 'start');
  offersButton(text);
  assert.ok(has(text, ADVICE.antivirus) && has(text, ADVICE.reinstall), text);
});

test('as duas desistências e a sem motivo conhecido têm frases diferentes, todas com o botão', () => {
  const texts = ['crash', 'start', undefined].map((reason) => screen([{ type: 'engine_status', status: 'stopped', code: 1, restart_in: null, reason }]).text);
  texts.forEach(offersButton);
  assert.equal(new Set(texts).size, 3);
});

test('código 76: a mensagem do motor inteira na faixa, sem mandar tentar de novo', async () => {
  const h = supervised();
  h.last().emit('spawn');
  await h.last().say({ type: 'db_problem', message: DB_MESSAGE });
  h.last().die(DB_PROBLEM_EXIT);
  const { text, engine, kind } = screen(h.sent);
  assert.equal(text, DB_MESSAGE);
  assert.equal(kind, 'stopped');
  assert.equal(engine.gaveUp, false);
  assert.equal(engine.reason, 'database');
});

for (const [name, fail, shown] of [
  ['caiu', crashes, 'restarting'],
  ['nunca subiu', neverStarts, 'starting'],
]) {
  test(`${name}, ainda tentando: nada manda reinstalar nem cita botão (faixa, overlay, rodapé e pergunta)`, () => {
    const h = supervised();
    for (let i = 1; i < MAX_FAILURES; i += 1) {
      fail(h.last());
      const { engine, text, prompt } = screen(h.sent);
      assert.equal(engineDown(engine), false);
      assert.equal(h.statuses().at(-1).message, MESSAGES[shown]);
      assert.equal(h.sent.at(-1).message, MESSAGES[shown], 'a linha do rodapé');
      for (const line of [text, engine.detail, h.sent.at(-1).message, prompt.text]) stillTrying(line);
      assert.equal(prompt.retry, null);
      h.run();
    }
    fail(h.last());
    assert.equal(engineDown(screen(h.sent).engine), true);
    assert.notEqual(h.statuses().at(-1).message, MESSAGES[shown]);
  });
}

test('motor voltando: a frase some quando ele volta', () => {
  const h = supervised();
  crashes(h.last());
  h.run();
  h.last().emit('spawn');
  assert.equal(screen(h.sent).text, null);
  assert.equal(screen(h.sent).recovered, 1);
});

test('status do overlay e da dashboard distingue a preparação, o banco em espera, a parada e o primeiro mapa', () => {
  const initial = { alive: false };
  assert.equal(trackingStatus(initial, null), 'Preparando o motor…');
  for (const problem of [
    engineProblem({ ...initial, engineStatus: 'stopped' }),
    engineProblem({ ...initial, dbWait: { kind: 'db_wait', title: 'Banco em uso' } }),
  ]) {
    assert.equal(trackingStatus(initial, problem), problem.title);
  }
  assert.equal(trackingStatus({ alive: true, location: 'map' }, null), 'No mapa');
});

test('o texto do overlay nunca cita botão da dashboard', () => {
  for (const text of Object.values(MESSAGES)) assert.ok(!has(text, LABELS.retry) && !has(text, LABELS.leave), text);
});

test('o rodapé se cala com o motor parado de vez (a faixa já diz) e só então', () => {
  const h = supervised();
  crashes(h.last());
  assert.equal(footerText(screen(h.sent).engine, 'linha'), 'linha');
  assert.equal(footerText({ gaveUp: true }, 'linha'), '');
  assert.equal(footerText({ dbProblem: true }, 'linha'), '');
  assert.equal(footerText(ENGINE_UNKNOWN, 'linha'), 'linha');
});

test('log parado e motor mudo: a faixa leva o detalhe e não oferece botão', () => {
  for (const kind of ['log', 'stale']) {
    const text = problemText({ kind, detail: 'C:/x' }, { gaveUp: true });
    assert.ok(has(text, 'C:/x'));
    assert.ok(!has(text, LABELS.retry));
  }
});

test('parado de vez: nenhum texto de espera continua na tela; reiniciando ou subindo, continua', () => {
  const down = screen([{ type: 'engine_status', status: 'stopped', code: DB_PROBLEM_EXIT, restart_in: null, message: DB_MESSAGE }]).engine;
  const again = screen([{ type: 'engine_status', status: 'stopped', code: 1, restart_in: 3 }]).engine;
  assert.notEqual(waitText(down, 'espera'), 'espera');
  assert.notEqual(waitText({ gaveUp: true }, 'espera'), 'espera');
  for (const state of [ENGINE_UNKNOWN, again]) assert.equal(waitText(state, 'espera'), 'espera');
  const log = (wait) => startupChecks({}, null, 0, wait).find((row) => row.id === 'log').detail;
  assert.equal(
    log((text) => waitText(down, text)),
    waitText(down, log()),
    'a verificação ao abrir também',
  );
  assert.notEqual(
    log((text) => waitText(down, text)),
    log(),
  );
});

test('guia do Breu: espera o motor parado de vez e o que já esperava', () => {
  const free = { prompt: null, receipt: null, opening: undefined, logBlocking: false, checkBlocking: false, running: false, state: ENGINE_UNKNOWN };
  assert.equal(guideAllowed(free), true);
  const blocks = [{ prompt: {} }, { receipt: {} }, { opening: true }, { logBlocking: true }, { state: { gaveUp: true } }, { state: { dbProblem: true } }];
  for (const block of blocks) {
    assert.equal(guideAllowed({ ...free, ...block }), false, JSON.stringify(block));
    assert.equal(guideAllowed({ ...free, ...block, running: true }), false, JSON.stringify(block));
  }
  assert.equal(guideAllowed({ ...free, checkBlocking: true }), false);
  assert.equal(guideAllowed({ ...free, checkBlocking: true, running: true }), true, 'em andamento, não para pela verificação');
});

// ---------- Session prompt ----------

const stopped = (extra) => ({ ...ENGINE_UNKNOWN, status: 'stopped', ...extra });
const PROMPT_STATES = {
  respondendo: { ...ENGINE_UNKNOWN, status: 'running', ready: true },
  voltando: { ...ENGINE_UNKNOWN, status: 'running' },
  reiniciando: stopped({ detail: MESSAGES.restarting, reason: 'crash' }),
  'desistiu: caiu': stopped({ gaveUp: true, reason: 'crash' }),
  'desistiu: não subiu': stopped({ gaveUp: true, reason: 'start' }),
  'banco que não abre': stopped({ dbProblem: true, reason: 'database', detail: DB_MESSAGE }),
};

test('pergunta da sessão: em todo estado há uma saída, e a frase só cita botão que existe', () => {
  for (const [name, state] of Object.entries(PROMPT_STATES)) {
    const view = sessionPromptView(state);
    assert.equal(view.proceed.locked, false, name);
    assert.equal(view.proceed.action, state.ready ? 'continue' : 'dismiss', name);
    assert.equal(view.proceed.label, state.ready ? LABELS.proceed : LABELS.leave, name);
    assert.equal(view.fresh.locked, !state.ready, name);
    assert.equal(Boolean(view.retry), state.gaveUp, name);
    assert.equal(view.text === '', state.ready, `${name}: aviso só sem motor que responda`);
    citesOnlyWhatExists(view);
  }
});

test('pergunta da sessão: banco que não abre leva a mensagem do motor e a saída, sem prometer que ele volta', () => {
  const { text } = sessionPromptView(PROMPT_STATES['banco que não abre']);
  assert.ok(has(text, DB_MESSAGE) && has(text, LABELS.leave), text);
  assert.notEqual(text, sessionPromptView(PROMPT_STATES.reiniciando).text);
  for (const promise of PROMISES) assert.ok(!has(text, promise), text);
});

test('pergunta da sessão: quem desistiu diz o mesmo que a faixa, com antivírus e reinstalar se nunca subiu', () => {
  for (const reason of ['crash', 'start']) {
    const state = stopped({ gaveUp: true, reason });
    const { text } = sessionPromptView(state);
    offersButton(text);
    assert.equal(text, problemText({ kind: 'stopped' }, state));
  }
  const { text } = sessionPromptView(PROMPT_STATES['desistiu: não subiu']);
  assert.ok(has(text, ADVICE.antivirus) && has(text, ADVICE.reinstall));
});

test('pergunta da sessão: resposta enviada trava os dois botões; "tentar de novo" em curso trava o dele', () => {
  const sent = sessionPromptView(PROMPT_STATES.respondendo, { waiting: true });
  assert.ok(sent.proceed.locked && sent.fresh.locked);
  const { retry } = sessionPromptView(PROMPT_STATES['desistiu: caiu'], { restarting: true });
  assert.deepEqual(retry, { label: LABELS.retrying, locked: true });
});

// The real prompt (useSessionPrompt) connected to a real supervisor.
function promptOn(h, clock = { now: 0, pending: null }) {
  const engine = ref(ENGINE_UNKNOWN);
  const emitted = [];
  let seen = 0;
  const sync = () => {
    for (; seen < h.sent.length; seen += 1) engine.value = engineMessageStep(engine.value, h.sent[seen], 0).next;
  };
  sync(); // the prompt mounts with the engine state already known
  const prompt = useSessionPrompt({
    engine: () => engine.value,
    restarting: () => false,
    emit: (...args) => emitted.push(args),
    guard: createClickGuard({ now: () => clock.now, ms: 450 }),
    timers: { setTimeout: (fn) => (clock.pending = fn), clearTimeout: () => (clock.pending = null) },
  });
  const wait = (ms) => (clock.now += ms);
  return { ...prompt, emitted, sync, wait, clock };
}

async function answering(h) {
  h.last().emit('spawn');
  await h.last().say({ type: 'state', session_prompt: { id: 1 } });
  const p = promptOn(h);
  p.wait(1000);
  return p;
}

test('depois de "Tentar de novo": o clique e o Esc que eram para sair nunca respondem ao motor que acabou de subir', async () => {
  const h = supervised();
  const p = await answering(h);
  p.remember.value = true;
  h.last().die(1);
  for (let i = 1; i < MAX_FAILURES; i += 1) {
    h.run();
    crashes(h.last());
  }
  p.sync();
  p.wait(1000);
  assert.ok(p.view.value.retry);
  h.supervisor.retry();
  h.last().emit('spawn'); // 'running' with the old prompt still on the screen
  p.sync();
  p.wait(1000);
  p.startNew();
  assert.deepEqual(p.emitted, [], 'começar nova não vale antes do primeiro state');
  p.proceed();
  assert.deepEqual(p.emitted, [['dismiss']], 'sai sem responder');
  await h.last().say({ type: 'state' });
  p.sync();
  p.wait(100);
  p.proceed(); // click in flight: the button changed function under the cursor
  p.startNew();
  assert.deepEqual(p.emitted, [['dismiss']]);
  p.wait(400);
  p.proceed();
  assert.deepEqual(p.emitted.at(-1), ['answer', 'continue', true], 'o motor novo respondeu: agora vale');
});

test('duplo clique em "Agora não" com o motor voltando: o 2º não responde na pergunta que reabriu no mesmo lugar', async () => {
  const h = supervised();
  const first = await answering(h);
  h.last().die(1);
  h.run();
  h.last().emit('spawn');
  first.sync();
  first.wait(1000);
  first.proceed();
  assert.deepEqual(first.emitted, [['dismiss']]);
  await h.last().say({ type: 'state', session_prompt: { id: 1 } }); // Dashboard mounts another prompt
  const second = promptOn(h, first.clock);
  second.wait(150);
  second.proceed();
  second.startNew();
  assert.deepEqual(second.emitted, []);
  second.wait(400);
  second.proceed();
  assert.deepEqual(second.emitted, [['answer', 'continue', false]]);
});

test('reinício planejado (Client.txt trocado, banco restaurado): a pergunta também espera o state do motor novo', async () => {
  for (const restart of [(h) => h.supervisor.restart(), (h) => h.last().die(75)]) {
    const h = supervised();
    const p = await answering(h);
    h.last().kill = () => h.last().die(null);
    restart(h);
    h.run();
    h.last().emit('spawn');
    p.sync();
    p.wait(1000);
    p.startNew();
    assert.deepEqual(p.emitted, []);
    assert.equal(p.view.value.proceed.action, 'dismiss');
  }
});

test('um clique por resposta; o motor que cai no meio solta a trava e a resposta não fica presa', async () => {
  const h = supervised();
  const p = await answering(h);
  p.proceed();
  p.proceed();
  p.startNew();
  assert.deepEqual(p.emitted, [['answer', 'continue', false]]);
  assert.ok(p.view.value.proceed.locked);
  h.last().die(1);
  p.sync();
  p.wait(1000);
  assert.equal(p.clock.pending, null);
  p.proceed();
  assert.deepEqual(p.emitted.at(-1), ['dismiss']);
  h.run();
  h.last().emit('spawn');
  await h.last().say({ type: 'state' });
  p.sync();
  p.wait(1000);
  p.startNew();
  assert.deepEqual(p.emitted.at(-1), ['answer', 'new', false]);
  assert.ok(p.view.value.proceed.locked && p.view.value.fresh.locked);
  p.clock.pending(); // 8 s without a response
  assert.ok(!p.view.value.proceed.locked && !p.view.value.fresh.locked, 'o botão volta a parecer disponível');
  p.proceed();
  assert.deepEqual(p.emitted.at(-1), ['answer', 'continue', false]);
});


test('the permanent Windows media stop keeps its instructions in all languages', () => {
  const { next: state } = engineMessageStep(ENGINE_UNKNOWN, { type: 'engine_status', status: 'stopped', code: 78, reason: 'media', seq: 1 }, 0);
  const messages = new Set();
  try {
    for (const locale of ['en', 'pt-BR', 'ja']) {
      setLanguage(locale);
      const problem = engineProblem({ engineStatus: state.status, engineReason: state.reason, engineDetail: state.detail });
      assert.equal(engineDown(state), true);
      assert.equal(problem.showDetail, true);
      assert.match(problemText(problem, state), /Media Feature Pack/);
      assert.equal(sessionPromptView(state).retry, null);
      messages.add(problem.detail);
    }
    assert.equal(messages.size, 3);
  } finally {
    setLanguage('pt-BR');
  }
});
