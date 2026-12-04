// Tests for the Drops tab's wording about excluded maps (mapDropsOutside.js) and how the response reaches the UI (mapDrops.js).
// tools/stock_test.mjs imports this, so it runs in `npm test`. To run it alone: node --test tools/map_drops_checks.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { useMapDrops } from '../overlay/src/dashboard/mapDrops.js';
import { outsideTexts } from '../overlay/src/dashboard/mapDropsOutside.js';
import { REASONS as CONFIDENCE_REASONS } from '../overlay/src/confidence.js';

const LEAGUE = 'Runes of Aldur';
const TABLE = [{ area: 'MapPit', runs: 4 }];
const KEYS = ['counted', 'partial', 'open', 'unfinished', 'unreadable', 'other_league', 'no_league'];
const REASONS = KEYS.slice(1);
const ZERO = Object.fromEntries(KEYS.map((key) => [key, 0]));
const GENERIC = 'Nenhum mapa entrou nesta tabela no período.';
const reply = (outside, extra = {}) => ({ maps: [], range: 'all', session: 1, league: LEAGUE, ...extra, outside: { ...ZERO, areas: [], ...outside } });
const empty = (outside, extra) => outsideTexts(reply(outside, extra)).empty.title;
const note = (outside, extra) => outsideTexts(reply({ counted: 4, ...outside }, { maps: TABLE, ...extra })).note;

test('Drops usa o motivo do selo para mapas ilegíveis', () => {
  for (const count of [1, 2]) {
    const reason = CONFIDENCE_REASONS.unreadable(count);
    for (const show of [empty, note]) {
      assert.ok(show({ unreadable: count }).includes(reason));
      assert.ok(show({ unreadable: count, partial: 3 }).includes(reason));
    }
  }
});

// What identifies each reason in the message without relying on the full wording.
const MARK = {
  partial: /lucro parcial \(sem leitura completa\)/,
  open: /em andamento/,
  unfinished: /fic(ou|aram) abertos?/,
  unreadable: /mapa(?:s ilegíveis| ilegível) fora da soma/,
  other_league: /de outra liga/,
  no_league: /sem liga registrada/,
};
const marks = (text) => REASONS.filter((reason) => MARK[reason].test(text));
const CERTAIN = /^Nenhum mapa gravado|^O único|^Os \d|^Nenhum dos/; // messages that make a statement about all maps

// The list comes from the left_out code: a new engine reason without text here fails this test.
test('cada motivo que o motor pode mandar tem texto nesta tela', () => {
  const source = readFileSync(new URL('../truediv/map_drops.py', import.meta.url), 'utf8');
  const [, names] = source.match(/dict\.fromkeys\(\(([^)]*)\), 0\)/);
  const sent = [...names.matchAll(/"(\w+)"/g)].map((match) => match[1]);
  assert.deepEqual([...sent].sort(), [...KEYS].sort());
});

for (const reason of REASONS.filter((key) => key !== 'unreadable')) {
  test(`${reason}: o motivo certo, no singular e no plural, com a tabela vazia e com mapas`, () => {
    const texts = { one: empty({ [reason]: 1 }), many: empty({ [reason]: 2 }), noteOne: note({ [reason]: 1 }), noteMany: note({ [reason]: 2 }) };
    for (const text of Object.values(texts)) assert.deepEqual(marks(text), [reason], text);
    assert.match(texts.one, /^O único mapa desta sessão /);
    assert.match(texts.many, /^Os 2 mapas desta sessão /);
    assert.match(texts.noteOne, /^1 mapa de fora: (?!que )\D+\.$/);
    assert.match(texts.noteMany, /^2 mapas de fora: (?!que )\D+\.$/);
    for (const word of [' são ', 'estão', 'ficaram', 'leem', 'têm', 'abertos', 'gravados'])
      assert.ok(!texts.one.includes(word) && !texts.noteOne.includes(word), word);
    for (const word of ['único', 'está ', 'ficou', 'lê.', 'aberto.', 'gravado ']) assert.ok(!texts.many.includes(word) && !texts.noteMany.includes(word), word);
  });
}

test('vários motivos: cada número com o seu motivo, e o total é a soma', () => {
  const counts = { partial: 11, open: 1, unfinished: 13, unreadable: 14, other_league: 15, no_league: 16 };
  for (const text of [empty(counts), note(counts)]) {
    assert.match(text, /\b70 mapas\b/);
    const parts = text
      .split(': ')[1]
      .replace(/\.$/, '')
      .split(/, | e (?=\d)/);
    assert.equal(parts.length, 6, text);
    for (const part of parts) {
      const [reason] = marks(part);
      assert.equal(Number.parseInt(part, 10), counts[reason], part);
    }
  }
  assert.match(empty(counts), /^Nenhum dos 70 mapas desta sessão entrou: /);
  assert.match(note({ partial: 1200 }), /^1\.200 mapas de fora/);
});

test('sem mapa nenhum, a frase diz do que é a tabela; com a tabela cheia e nada de fora, não há nota', () => {
  const of = (range, session) => empty({}, { range, session });
  assert.equal(of('all', 'all'), 'Nenhum mapa gravado.');
  assert.equal(of('all', 3), 'Nenhum mapa gravado nesta sessão.');
  assert.equal(of('week', 'all'), 'Nenhum mapa gravado no período.');
  assert.equal(of('today', 3), 'Nenhum mapa gravado nesta sessão no período.');
  assert.equal(empty({ open: 1 }, { session: 'all' }), 'O único mapa está em andamento.');
  assert.equal(empty({ partial: 2 }, { range: 'week', session: 'all' }), 'Os 2 mapas do período estão com lucro parcial (sem leitura completa).');
  assert.deepEqual(outsideTexts(reply({ counted: 4 }, { maps: TABLE })), { empty: null, note: '' });
});

test('mapa em andamento: não promete entrar ao fechar (ele pode fechar com entrada sem leitura)', () => {
  for (const text of [empty({ open: 1 }), note({ open: 1 })]) assert.doesNotMatch(text, /quando|entra|fechar/);
});

test('tabela dos mapas sem liga registrada: o que ficou de fora tem liga, não é "de outra liga"', () => {
  for (const n of [1, 2]) {
    for (const text of [empty({ other_league: n }, { league: 'unknown' }), note({ other_league: n }, { league: 'unknown' })]) {
      assert.match(text, /(com|tem|têm) liga registrada/);
      assert.doesNotMatch(text, /outra liga|sem liga/);
    }
  }
  const detail = (league) => outsideTexts(reply({}, { league })).empty.detail;
  assert.match(detail('unknown'), /sem liga registrada/);
  assert.match(detail(LEAGUE), /da liga Runes of Aldur/);
  for (const none of [null, undefined]) assert.doesNotMatch(detail(none), /liga/);
});

// ---------- Old engine, missing or invalid field, unknown reason: do not break or make anything up ----------

const raw = (outside, maps) => outsideTexts({ maps, range: 'all', session: 1, league: LEAGUE, outside });

test('motor sem o campo `outside`: a frase geral e nenhuma nota', () => {
  for (const outside of [undefined, null, 'x', 3, true, [], {}]) {
    assert.equal(raw(outside, []).empty.title, GENERIC);
    assert.deepEqual(raw(outside, TABLE), { empty: null, note: '' });
  }
  for (const maps of [null, undefined]) assert.equal(outsideTexts({ maps }).note, '');
});

test('campo ausente ou que não é contagem: nada é afirmado de todos os mapas', () => {
  for (const key of KEYS) {
    const other = key === 'partial' ? 'open' : 'partial';
    for (const value of [undefined, null, NaN, Infinity, -1, 1.5, '2', true, {}]) {
      const alone = { ...ZERO, [key]: value };
      const along = { ...alone, [other]: 2 };
      assert.equal(raw(alone, []).empty.title, GENERIC, `${key} ${value}`);
      assert.equal(raw(alone, TABLE).note, '');
      const title = raw(along, []).empty.title;
      assert.doesNotMatch(title, CERTAIN);
      for (const text of [title, raw(along, TABLE).note]) {
        assert.match(text, /Pelo menos 2 mapas de fora: /);
        assert.doesNotMatch(text, /undefined|null|NaN|Infinity|∞|true|object|-1|1[.,]5/);
        assert.deepEqual(marks(text), [other]);
      }
    }
  }
});

test('motivo que esta tela não conhece: só o que ela conhece, como mínimo; herdado do Object não é motivo', () => {
  for (const extra of [{ novo: 4 }, { novo: NaN }, { toString: 4 }, { constructor: 2 }]) {
    assert.equal(empty(extra), GENERIC);
    assert.equal(note(extra), '');
    assert.equal(empty({ ...extra, partial: 1 }), `${GENERIC} Pelo menos 1 mapa de fora: com lucro parcial (sem leitura completa).`);
    assert.match(note({ ...extra, partial: 3 }), /^Pelo menos 3 mapas de fora: /);
  }
  assert.equal(note({ novo: 0, areas: [{ partial: 9 }], partial: 1 }), '1 mapa de fora: com lucro parcial (sem leitura completa).');
});

test('tabela vazia com mapas contados não afirma nada', () => {
  assert.equal(empty({ counted: 2 }), GENERIC);
  assert.doesNotMatch(empty({ counted: 2, partial: 1 }), CERTAIN);
});

// ---------- The response in the UI ----------

function screen() {
  const drops = useMapDrops({ command: () => {} });
  const answer = (session, outside, extra) => drops.onMessage({ type: 'map_drops', ...reply(outside, { session, ...extra }) });
  return { drops, answer };
}

test('os textos são da mesma resposta que a tabela: a de outro pedido não mostra nada', () => {
  const { drops, answer } = screen();
  assert.equal(drops.outside.value, null);
  drops.request(1, 'all', { league: LEAGUE });
  assert.equal(drops.outside.value, null); // loading
  answer(2, { partial: 5 }); // late response from the previous request
  assert.equal(drops.maps.value, null);
  assert.equal(drops.outside.value, null);
  answer(1, { open: 1 });
  assert.deepEqual(drops.maps.value, []);
  assert.equal(drops.outside.value.empty.title, 'O único mapa desta sessão está em andamento.');
  drops.request(1, 'all', { keep: true, league: LEAGUE }); // a map ended: the table and text stay until the response
  assert.equal(drops.outside.value.empty.title, 'O único mapa desta sessão está em andamento.');
  answer(1, { counted: 4, no_league: 2 }, { maps: TABLE });
  assert.deepEqual(drops.maps.value, TABLE);
  assert.deepEqual(drops.outside.value, { empty: null, note: '2 mapas de fora: sem liga registrada.' });
  drops.request(1, 'week', { league: LEAGUE });
  assert.equal(drops.outside.value, null);
});

test('motor antigo, sem liga e sem `outside` na resposta: a tabela aparece como antes', () => {
  const { drops } = screen();
  drops.request(1, 'all');
  drops.onMessage({ type: 'map_drops', session: 1, range: 'all', maps: TABLE });
  assert.deepEqual(drops.maps.value, TABLE);
  assert.deepEqual(drops.outside.value, { empty: null, note: '' });
});
