// Tests for Maps view numbers (periodTotals.js and useRunHistory.js). tools/coverage_test.mjs imports them, so they run in
// `npm test`; to run alone: node --test tools/period_totals_checks.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { combineConfidence, confidenceTitle } from '../overlay/src/confidence.js';
import { periodRuns } from '../overlay/src/dashboard/periodTotals.js';
import { mixedNote } from '../overlay/src/league.js';
import { mergeLoot, quoteLines } from '../overlay/src/quotes.js';
import { assertShows, iso, LIMIT, Motor, naive, near, random, screen } from './history_kit.mjs';

// ---------- G1: the UI numbers count all maps in the period, beyond the 500 in the list ----------
// The real useRunHistory, with a fake engine that follows the contract in truediv/period_totals.py. The contract itself
// is checked against real engine messages in tests/fixtures/history_totals.json (last test).

for (const count of [0, 1, 499, 500, 501, 700, 2500]) {
  for (const open of [false, true]) {
    test(`tela com ${count} mapas ${open ? 'e um em andamento' : 'fechados'}: todos os números contam todos`, (t) => {
      const build = (i) => ({ loot_divine: (i % 7) * 0.37, cost_divine: 0.0324, deaths: i % 3 ? 0 : 1, state: i % 11 ? 'confirmed' : 'partial' });
      const motor = new Motor().session(1).add(20, build).session(2).add(count, build);
      if (open) motor.enter();
      const everything = [...motor.chosen(2)];
      for (const [choice, maps] of [
        ['active', everything],
        ['all', motor.chosen('all')],
      ]) {
        const view = screen(t, { choice });
        const history = motor.history(choice === 'all' ? 'all' : 2);
        assertShows(view.feed(motor.state(), history), maps, `${choice}: state, history`);
        assertShows(view.feed(motor.state()), maps, `${choice}: state de novo`);
        assertShows(view.feed(history, motor.state(), history), maps, `${choice}: history repetido`);
        assert.ok(view.history.runs.value.length <= LIMIT);
      }
      const other = screen(t, { choice: 1 });
      assertShows(other.feed(motor.state(), motor.history(1)), motor.chosen(1), 'outra sessão');
    });
  }
}

test('o caso da revisão: 700 mapas de 1 div mostram 700, e a lista segue com 500', (t) => {
  const motor = new Motor().session(1).add(700);
  const { history } = screen(t);
  const view = screen(t);
  view.feed(motor.state(), motor.history());
  const { totals, runs, historyTotal, cumulative } = view.history;
  assert.deepEqual([totals.value.loot, totals.value.count, totals.value.deaths], [700, 700, 700]); // were 500, 500, and 500
  assert.deepEqual([runs.value.length, historyTotal.value], [500, 700]);
  assert.deepEqual([cumulative.value[0].value, cumulative.value[499].value], [201, 700]); // part of the oldest 200
  assert.equal(history.totals.value.count, 0, 'sem resposta do motor, nenhum número');
});

test('cada período: a conta é a do período, e trocar de período não mostra a conta do anterior', (t) => {
  const motor = new Motor().session(1).add(900);
  const since = { all: null, month: iso(1200), week: iso(6500), today: iso(8990) };
  motor.enter();
  const view = screen(t);
  view.feed(motor.state());
  for (const range of ['all', 'month', 'week', 'today', 'all']) {
    view.mapsRange.value = range;
    if (range !== 'all' || view.history.totals.value.count === 0) assert.equal(view.history.totals.value.count, 0, `${range}: antes da resposta`);
    view.feed(motor.history(1, 'outro'), motor.history(2, range)); // responses to requests the UI has already replaced
    assertShows(view.feed(motor.history(1, range, since[range])), motor.chosen(1, since[range]), range);
    assertShows(view.feed(motor.state()), motor.chosen(1, since[range]), `${range}: com o estado`);
  }
});

test('mapa aberto de antes do começo do período fica fora dele, como nas estatísticas', (t) => {
  const motor = new Motor().session(1).add(3).enter();
  const view = screen(t, { range: 'today' });
  view.feed(motor.state(), motor.history(1, 'today', iso(motor.minute + 1)));
  assertShows(view.history, [], 'depois do history');
  assertShows(view.feed(motor.state()), [], 'o estado não o traz de volta');
});

// The map in progress with the two messages in either order. `truth` is what the engine holds when the last message went out.
const STEPS = {
  'mapa novo': (m) => m.enter(),
  'mapa novo firme': (m) => m.enter('firm'),
  'mapa novo "?"': (m) => m.enter('unknown'),
  'reentrada firme': (m) => m.enter('firm').back(3).again(),
  'volta lida': (m) => m.enter().back(3),
  reentrada: (m) => m.enter().back(3).again(),
  'reentrada lida': (m) => m.enter().back(3).again().back(2),
  'mapa que fecha': (m) => m.enter().back(3).close(),
  'fecha e abre outro': (m) => m.enter().back(3).enter(),
  'fecha sem leitura e abre outro': (m) => m.enter().enter(),
  'dois mapas inteiros': (m) => m.enter().back(1).enter().back(2).close(),
  'segundos passam': (m) => (m.open && (m.open.seconds += 7), m),
  nada: (m) => m,
};
for (const limit of [3, 500]) {
  for (const [before, first] of Object.entries(STEPS)) {
    for (const [between, second] of Object.entries(STEPS)) {
      test(`ordem das mensagens (lista de ${limit}): ${before}, depois ${between}`, (t) => {
        for (const choice of ['active', 'all']) {
          const motor = new Motor(limit).session(9).add(4).session(1).add(6);
          const scope = choice === 'all' ? 'all' : 1;
          const view = screen(t, { choice });
          const check = (text) => assertShows(view.history, motor.chosen(scope), `${choice}, ${text}`);
          first(motor);
          view.feed(motor.state(), motor.history(scope));
          check('state, history');
          second(motor);
          view.feed(motor.state());
          check('só o state novo');
          view.feed(motor.history(scope));
          check('history depois do state');
          second(motor);
          view.feed(motor.history(scope));
          check('só o history novo');
          view.feed(motor.state());
          check('state depois do history');
          const [history, state] = [motor.history(scope), motor.state()];
          view.feed(history, history, state, state);
          check('mensagens repetidas');
        }
      });
    }
  }
}

test('sessão nova e sessão antiga ativada de novo: nunca soma os mapas da outra', (t) => {
  const motor = new Motor(5).session(1).add(40).session(2).add(8).enter();
  const active = screen(t);
  const everything = screen(t, { choice: 'all' });
  const both = (...messages) => [active, everything].forEach((view) => view.feed(...messages));
  both(motor.state(), motor.history(2), motor.history('all'));
  assertShows(active.history, motor.chosen(2), 'antes');
  const all = motor.chosen('all');
  for (const next of [3, 1, 2]) {
    motor.close().session(next);
    both(motor.state()); // the new session state arrives before the response
    assert.equal(active.history.waiting.value, true, 'a vista da ativa espera a resposta da sessão nova');
    assert.equal(active.history.totals.value.count, 0);
    assert.equal(everything.history.totals.value.count, all.length, `todas: nenhum mapa a mais nem a menos na sessão ${next}`);
    both(motor.history(next), motor.history('all'));
    assertShows(active.history, motor.chosen(next), `sessão ${next}`);
    assertShows(everything.history, motor.chosen('all'), `todas, com a ${next} ativa`);
    motor.enter().back(next);
    both(motor.state());
    assertShows(active.history, motor.chosen(next), `sessão ${next}: mapa novo`);
    assertShows(everything.history, motor.chosen('all'), `todas: mapa novo na ${next}`);
    motor.close();
    both(motor.history(next), motor.history('all'));
    all.length = motor.chosen('all').length;
  }
});

for (let seed = 1; seed <= 40; seed += 1) {
  test(`sequência aleatória ${seed}: a tela é a soma ingênua depois de cada mensagem`, (t) => {
    const roll = random(seed);
    const build = () => ({ loot_divine: roll(900) / 100, cost_divine: roll(40) / 100, deaths: roll(3), league: roll(5) ? 'Aldur' : null });
    const motor = new Motor(1 + roll(12)).session(1).add(roll(20), build).session(2).add(roll(25), build);
    const views = { active: screen(t), all: screen(t, { choice: 'all' }), 1: screen(t, { choice: 1 }) };
    const scope = { active: 2, all: 'all', 1: 1 };
    for (const [name, view] of Object.entries(views)) view.feed(motor.state(), motor.history(scope[name]));
    const steps = Object.values(STEPS);
    for (let step = 0; step < 14; step += 1) {
      steps[roll(steps.length)](motor);
      for (const [name, view] of Object.entries(views)) {
        const messages = [() => motor.state(), () => motor.history(scope[name])];
        for (let sent = 0; sent < 1 + roll(3); sent += 1) {
          view.feed(messages[roll(2)]());
          assertShows(view.history, motor.chosen(scope[name]), `passo ${step}, ${name}`);
        }
      }
    }
    assertShows(views[1].feed(motor.history(1)), motor.chosen(1), 'a outra sessão');
  });
}

test('vários mapas novos no state entram na lista do mais novo ao mais antigo', (t) => {
  // The state sends maps from newest to oldest; the list and chart rely on order regardless of how the message orders them.
  const motor = new Motor().session(1).add(3);
  const history = motor.history();
  for (let i = 0; i < 3; i += 1) motor.enter().back(i + 1);
  for (const shuffle of [(runs) => runs, (runs) => [...runs].reverse(), (runs) => [runs[1], ...runs.slice(2), runs[0]]]) {
    const view = screen(t);
    const state = motor.state();
    view.feed(motor.state(), history, { ...state, runs: shuffle(state.runs) });
    assert.deepEqual(
      view.history.runs.value.map((run) => run.number),
      [6, 5, 4, 3, 2, 1],
    );
    assertShows(view.history, motor.chosen(1), 'com os mapas novos fora de ordem na mensagem');
  }
});

test('mapa com número não finito (null na mensagem) fica fora da soma, e não como zero', (t) => {
  const motor = new Motor().session(1).add(3).enter().back(2);
  const history = motor.history();
  motor.enter().back(5);
  const good = motor.chosen(1).slice(0, 4);
  for (const field of ['loot_divine', 'cost_divine', 'profit_divine', 'seconds']) {
    const state = motor.state();
    const broken = { ...state.runs[0], [field]: null };
    const view = screen(t);
    view.feed(motor.state(), history, { ...state, runs: [broken, ...state.runs.slice(1)], current: broken });
    assertShows(view.history, good, `${field} null`);
  }
});

test('célula a conferir cujo mapa não se lê deixa o conjunto "?", e um mapa firme por cima não a esconde', (t) => {
  const motor = new Motor().session(1).add(3);
  const reasons = [{ code: 'unknown_cells', count: 2 }];
  const lost = { level: 'unknown', firm_share: 1, loot_divine: 3, firm_divine: 3, maps: { firm: 3, approx: 0, unknown: 0 }, reasons };
  const history = motor.history();
  const view = screen(t);
  view.feed(motor.state(), { ...history, totals: { ...history.totals, confidence: lost } });
  for (const maps of [lost.maps, { firm: 3, approx: 1, unknown: 0 }]) {
    const { level, maps: shown } = view.history.confidence.value;
    assert.deepEqual([level, shown], ['unknown', maps]);
    assert.match(confidenceTitle(view.history.confidence.value), /2 itens não lidos: o valor deles não entrou/);
    motor.enter().back(1);
    view.feed(motor.state());
  }
});

test('mapa que o motor não conseguiu somar deixa o conjunto "?", com o motivo, e some quando ele volta a se ler', (t) => {
  const motor = new Motor().session(1).add(3);
  const lost = {
    level: 'unknown',
    firm_share: 1,
    loot_divine: 3,
    firm_divine: 3,
    maps: { firm: 3, approx: 0, unknown: 0 },
    reasons: [{ code: 'unreadable', count: 2 }],
  };
  const history = motor.history();
  const broken = { ...history, totals: { ...history.totals, unreadable: 2, confidence: lost } };
  const view = screen(t);
  view.feed(motor.state(), broken);
  const shown = () => [view.history.confidence.value.level, view.history.confidence.value.reasons[0]?.code ?? null];
  assert.deepEqual(shown(), ['unknown', 'unreadable']);
  motor.enter().back(1); // a new confirmed map on top does not hide the missing ones
  view.feed(motor.state());
  assert.deepEqual(shown(), ['unknown', 'unreadable']);
  assert.deepEqual(view.history.confidence.value.maps, { firm: 3, approx: 1, unknown: 0 });
  assert.match(confidenceTitle(view.history.confidence.value), /2 mapas ilegíveis fora da soma/);
  assert.match(confidenceTitle({ level: 'approx', reasons: [{ code: 'damaged', count: 1 }] }), /1 mapa com um campo gravado ilegível/);
  view.feed(motor.history());
  assert.deepEqual(shown(), ['approx', 'unpriced']);
});

test('mapa que já está na lista não é somado de novo, mesmo com o número acima do que o motor contou', () => {
  // Restarted engine that renumbers the session: the list and totals come from the previous engine until the new response arrives.
  const motor = new Motor().session(1).add(4);
  const history = motor.history();
  const { rows, parts, added } = periodRuns({ ...history, totals: { ...history.totals, known: 2 } }, motor.state(), true);
  assert.deepEqual([rows.length, parts.length, added], [4, 0, 0]);
});

test('nota de ligas: conta as ligas dos mapas que não couberam na lista', (t) => {
  const motor = new Motor(3)
    .session(1)
    .add(2, () => ({ league: 'Forbidden Rites' }))
    .add(3);
  const { history } = screen(t);
  assert.equal(mixedNote(history.runs.value), null);
  const view = screen(t);
  view.feed(motor.state(), motor.history());
  assert.equal(mixedNote(view.history.runs.value)?.warn, true, 'o total soma as duas economias: a nota diz isso');
  assert.match(mixedNote(view.history.runs.value).short, /Aldur e Forbidden Rites/);
});

test('cotação média dos mapas de fora da lista diz o que é: não é uma cotação com data', () => {
  const [line] = quoteLines({ quotes: [{ quantity: 3, unit: 0.5, source: 'ninja', quoted_at: null, average: true }] }, String);
  assert.deepEqual([line.quantity, line.value], [3, '0.5 div']);
  assert.equal(line.detail, 'poe.ninja · valor médio dos mapas que não cabem na lista');
});

test('mapa esperando a volta: nunca firme, e a dúvida dele conta (motor de hoje e antigo)', (t) => {
  const old = ({ totals, older, ...message }) => message;
  for (const shape of [(message) => message, old]) {
    const mark = (motor) => {
      const view = screen(t);
      view.feed(motor.state(), shape(motor.history()));
      return view.history.confidence.value && [view.history.confidence.value.level, view.history.confidence.value.maps];
    };
    const only = (level) => new Motor().session(1).enter(level);
    assert.equal(mark(only('firm')), null, 'só ele: ainda não há selo');
    assert.equal(mark(only('firm').back(3).again()), null, 'na reentrada, também');
    assert.deepEqual(mark(only('firm').back(3)), ['firm', { firm: 1, approx: 0, unknown: 0 }], 'com a volta lida, conta');
    assert.deepEqual(mark(only('approx')), ['approx', { firm: 0, approx: 1, unknown: 0 }]);
    assert.deepEqual(mark(only('unknown').back(3).again()), ['unknown', { firm: 0, approx: 0, unknown: 1 }], 'o total soma o loot já lido dele');
    assert.deepEqual(mark(only('firm').back(1).enter('firm')), ['firm', { firm: 1, approx: 0, unknown: 0 }]);
  }
});

test('motor antigo ou demo sem o campo: a tela soma a lista, como antes', (t) => {
  const motor = new Motor().session(1).add(600).enter();
  const old = ({ type, range, session, runs, total }) => ({ type, range, session, runs, total });
  const view = screen(t);
  view.feed(motor.state(), old(motor.history()));
  const { totals, runs, historyTotal, confidence, cumulative } = view.history;
  const listed = naive(runs.value);
  assert.deepEqual([totals.value.count, totals.value.gross, totals.value.deaths], [500, listed.gross, listed.deaths]);
  assert.equal(historyTotal.value, 601);
  assert.deepEqual(confidence.value, combineConfidence(runs.value.filter((m) => m.state !== 'waiting' || m.confidence.level !== 'firm')));
  near(cumulative.value.at(-1).value, totals.value.loot, 'fim do gráfico');
  motor.enter(); // the map from state is added to the front of the list, and the previous one is removed from its spot just once
  view.feed(motor.state());
  assert.equal(runs.value.length, 501);
  view.feed({ ...old(motor.history()), total: undefined });
  assert.equal(historyTotal.value, 500);
});

// Real engine messages (generated and checked in tests/test_screen_contract.py). The rate and badge contract
// is in tools/rate_contract.mjs.
test('contrato com o motor: a tela mostra o que o recibo, a lista de sessões e a soma ingênua dizem', (t) => {
  const path = new URL('../tests/fixtures/history_totals.json', import.meta.url);
  const { scenes } = JSON.parse(readFileSync(path, 'utf8'));
  assert.ok(scenes.length >= 8);
  for (const { name, choice, range, messages, expected, confidence, loot, mixed } of scenes) {
    const view = screen(t, { choice, range });
    view.feed(...messages);
    const { totals, historyTotal, cumulative, runs } = view.history;
    assert.equal(view.history.waiting.value, false, name);
    const shown = { loot: totals.value.gross, cost: totals.value.cost, profit: totals.value.loot, deaths: totals.value.deaths, maps: totals.value.count };
    for (const field of Object.keys(expected)) near(shown[field], expected[field], `${name}: ${field}`);
    assert.equal(historyTotal.value, expected.maps, name);
    if (runs.value.length) near(cumulative.value.at(-1).value, expected.profit, `${name}: fim do gráfico`);
    assert.equal(view.history.confidence.value?.level, confidence?.level, `${name}: confiança`);
    assert.deepEqual(view.history.confidence.value?.maps, confidence?.maps, `${name}: mapas por nível`);
    const merged = Object.fromEntries(mergeLoot(runs.value).map((item) => [item.id, item]));
    assert.deepEqual(Object.keys(merged).sort(), Object.keys(loot).sort(), name);
    for (const [id, [quantity, total, unpriced]] of Object.entries(loot)) {
      assert.deepEqual([merged[id].quantity, merged[id].unpriced], [quantity, unpriced], `${name}: ${id}`);
      near(merged[id].total, total, `${name}: ${id}`);
    }
    assert.equal(mixedNote(runs.value) !== null, mixed, `${name}: nota de ligas`);
  }
});
