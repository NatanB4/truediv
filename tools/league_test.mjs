// Tests for league text (overlay/src/league.js). Run: node --test tools/league_test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import {
  leagueChip,
  leagueOptions,
  leagueTabs,
  leagueWarnings,
  leaguesOf,
  listText,
  mixKind,
  mixedNote,
  receiptLeagues,
  runLeagueMark,
} from '../overlay/src/league.js';
import { startupChecks } from '../overlay/src/engineHealth.js';
import { renderer } from './render_kit.mjs';

const ALDUR = 'Runes of Aldur';
const RITES = 'Forbidden Rites';
const launchViews = () =>
  (launchViews.draw ??= renderer({
    Banner: 'dashboard/LeagueBanner.vue',
    Notice: 'components/PriceUpdateNotice.vue',
    Stats: 'components/OverlayStats.vue',
  }));
const state = (extra) => ({
  id: ALDUR,
  name: ALDUR,
  confirmed: true,
  chosen_by: 'player',
  listed: true,
  available: [],
  session: [],
  ...extra,
});

test('the retired league banner says new maps have no valid league', async () => {
  const draw = await launchViews();
  const warning = await draw('Banner', { league: state({ listed: false, retired: true }) }, 'en');
  assert.match(warning.text, /New maps have no valid league/);
});

test('the price notice distinguishes the first snapshot from service failure', async () => {
  const draw = await launchViews();
  const show = async (ninja) =>
    (await draw('Notice', { live: { league: state(), prices: { enabled: true, updates: { ninja } } } }, 'en')).text;
  assert.match(await show('awaiting_snapshot'), /waiting for its first price snapshot/);
  assert.match(await show('failed'), /update unavailable/);
});

test('the overlay marks partial prices even when the last refresh failed', async () => {
  const draw = await launchViews();
  const { body } = JSON.parse(readFileSync(new URL('../tests/fixtures/price_contract/partial.json', import.meta.url), 'utf8'));
  const prices = { enabled: true, updates: { ninja: 'failed' }, pending_categories: body.pending_categories };
  const live = { league: state({ id: body.league }), prices };
  assert.match((await draw('Notice', { live }, 'en')).text, /Some item categories are still waiting for prices/);
  assert.match((await draw('Notice', { live }, 'en')).text, /update unavailable/);
});

test('the expanded overlay identifies the leagues combined in its session rate', async () => {
  const draw = await launchViews();
  const session = { runs: 2, rate_divine: 51, rate_map_seconds: 1200, rate_level: 'firm' };
  const first = { league: ALDUR, maps: 1 };
  const second = { league: RITES, maps: 1 };
  const mixed = { session, extended: true, sessionLeagues: [first, second] };
  const { text } = await draw('Stats', mixed, 'en');
  assert.match(text, /\+153 div\/h/);
  assert.match(text, /Runes of Aldur.*Forbidden Rites/);
  for (const props of [{ ...mixed, sessionLeagues: [{ ...first, maps: 2 }] }, { ...mixed, extended: false }]) {
    assert.doesNotMatch((await draw('Stats', props, 'en')).text, /Runes of Aldur|Forbidden Rites/);
  }
});

test('o chip nunca esconde uma liga sem confirmação', () => {
  assert.equal(leagueChip(null), null); // engine predating W7
  assert.deepEqual([leagueChip(state()).text, leagueChip(state()).tone], [ALDUR, 'ok']);
  const unconfirmed = leagueChip(state({ confirmed: false, chosen_by: null }));
  assert.deepEqual([unconfirmed.text, unconfirmed.tone], [`${ALDUR} · confirmar`, 'warn']);
  assert.match(unconfirmed.title, /ainda não confirmou/);
  assert.deepEqual([leagueChip(state({ id: null, name: null, confirmed: false })).text], ['Escolher a liga']);
  assert.equal(leagueChip(state({ listed: false })).tone, 'warn'); // league ended on the server
  assert.equal(leagueChip(state({ listed: null })).tone, 'ok'); // no list to check against
});

test('avisos: liga sem confirmação e sessão com mapas de mais de uma liga', () => {
  assert.deepEqual(leagueWarnings(null), []);
  assert.deepEqual(leagueWarnings(state()), []);
  const [warning] = leagueWarnings(state({ confirmed: false }));
  assert.deepEqual([warning.kind, warning.action, warning.other], ['unconfirmed', `Confirmar ${ALDUR}`, 'É outra liga']);
  assert.match(warning.text, /^Os preços em uso são de Runes of Aldur\./);
  const mixed = leagueWarnings(
    state({
      session: [
        { league: ALDUR, maps: 2 },
        { league: RITES, maps: 1 },
        { league: null, maps: 4 },
      ],
    }),
  );
  assert.deepEqual(
    mixed.map((w) => w.kind),
    ['mixed'],
  );
  assert.match(mixed[0].text, /Runes of Aldur, Forbidden Rites e Liga não registrada/);
  // Old maps (no league recorded) alongside maps from a single league: they may share an economy, so no warning banner.
  const legacy = state({
    session: [
      { league: null, maps: 7 },
      { league: ALDUR, maps: 1 },
    ],
  });
  assert.deepEqual(leagueWarnings(legacy), []);
  assert.deepEqual(
    [mixKind([null, ALDUR]), mixKind([ALDUR, RITES, null]), mixKind([ALDUR, ALDUR]), mixKind([null]), mixKind([])],
    ['legacy', 'mixed', 'none', 'none', 'none'],
  );
  assert.equal(leagueWarnings(state({ id: null, name: null, confirmed: false }))[0].kind, 'missing');
  // Ended league (removed from the server list): ask for another, regardless of confirmation; without a list to check, do nothing.
  for (const confirmed of [true, false]) {
    const [gone] = leagueWarnings(state({ listed: false, confirmed }));
    assert.deepEqual([gone.kind, gone.action], ['unlisted', 'Escolher a liga']);
    assert.match(gone.text, /^Runes of Aldur saiu da lista do servidor de cotações/);
  }
  assert.deepEqual(leagueWarnings(state({ listed: null })), []);
  assert.equal(listText(['A']), 'A');
  assert.equal(listText(['A', 'B']), 'A e B');
});

test('marca do mapa: não registrada, não confirmada ou de outra liga', () => {
  const league = state();
  assert.equal(runLeagueMark({ name: 'Pit' }, league), null); // old payload
  assert.equal(runLeagueMark({ league: ALDUR, league_confirmed: true }, league), null);
  assert.deepEqual([runLeagueMark({ league: null }, league).text, runLeagueMark({ league: null }, league).warn], ['liga não registrada', false]);
  const unconfirmed = runLeagueMark({ league: ALDUR, league_confirmed: false }, league);
  assert.deepEqual([unconfirmed.text, unconfirmed.warn], ['liga não confirmada', true]);
  assert.match(unconfirmed.title, /Runes of Aldur/);
  assert.equal(runLeagueMark({ league: RITES, league_confirmed: false }, league).text, `${RITES} · não confirmada`);
  assert.equal(runLeagueMark({ league: RITES, league_confirmed: true }, league).text, RITES);
});

test('lista de mapas que junta ligas avisa que o total soma economias', () => {
  const runs = [{ league: ALDUR }, { league: ALDUR }, { league: null }, { league: RITES }, { name: 'antigo' }];
  assert.deepEqual(leaguesOf(runs), [ALDUR, null, RITES]);
  assert.deepEqual(mixedNote(runs), {
    warn: true,
    text: 'Estes mapas são de Runes of Aldur, Liga não registrada e Forbidden Rites: o total soma economias diferentes.',
    short: 'Soma economias diferentes: Runes of Aldur, Liga não registrada e Forbidden Rites',
  });
  assert.equal(mixedNote([{ league: ALDUR }, { league: ALDUR }]), null);
  // Old maps alongside maps from one league: informational (they may share an economy), no warning.
  assert.deepEqual(mixedNote([{ league: null }, { league: ALDUR }]), {
    warn: false,
    text: 'Parte destes mapas não tem liga registrada (antigos ou feitos sem liga escolhida): o total pode somar economias diferentes.',
    short: 'Inclui mapas sem liga registrada',
  });
  assert.equal(mixedNote([{ league: null }, { league: null }]), null);
  assert.equal(mixedNote([{ name: 'antigo' }]), null);
});

test('abas das estatísticas: a liga em uso primeiro, mesmo sem mapas', () => {
  const buckets = [
    { league: null, runs: 300 },
    { league: RITES, runs: 40 },
  ];
  const tabs = leagueTabs(buckets, ALDUR, ALDUR);
  assert.deepEqual(
    tabs.map((t) => [t.key, t.label, t.runs, t.active, t.current]),
    [
      ['current', ALDUR, 0, true, true],
      ['unknown', 'Liga não registrada', 300, false, false],
      [RITES, RITES, 40, false, false],
    ],
  );
  assert.equal(leagueTabs(buckets, 'unknown', ALDUR).find((t) => t.active).key, 'unknown');
  assert.equal(leagueTabs(buckets, RITES, ALDUR).find((t) => t.active).key, RITES);
  assert.deepEqual(leagueTabs([], null, null), []);
});

test('recibo e seletor', () => {
  assert.equal(receiptLeagues([]), '');
  assert.equal(receiptLeagues([{ league: ALDUR, maps: 3 }]), ALDUR);
  assert.equal(
    receiptLeagues([
      { league: ALDUR, maps: 3 },
      { league: null, maps: 1 },
    ]),
    'Runes of Aldur (3 mapas) e Liga não registrada (1 mapa)',
  );
  const available = [
    { id: RITES, name: RITES, fetched_at: '2026-11-27T12:00:00+00:00' },
    { id: ALDUR, name: ALDUR, fetched_at: null },
  ];
  assert.deepEqual(
    leagueOptions(state({ available })).map((o) => [o.id, o.listed]),
    [
      [RITES, true],
      [ALDUR, true],
    ],
  );
  // the current league removed from the server list is still shown, marked
  assert.deepEqual(
    leagueOptions(state({ id: 'Liga Antiga', name: 'Liga Antiga', available })).map((o) => [o.id, o.listed]),
    [
      ['Liga Antiga', false],
      [RITES, true],
      [ALDUR, true],
    ],
  );
  assert.deepEqual(leagueOptions(null), []);
});

test('PC novo, sem liga: a marca do mapa não diz que ele é antigo, e a verificação não diz que a liga chega sozinha', () => {
  const { title, warn } = runLeagueMark({ league: null }, state());
  assert.equal(title, 'Mapa sem liga registrada (antigo ou feito sem liga escolhida): não dá para saber de qual economia era o preço.');
  assert.equal(warn, false);
  const live = { alive: true, league: { id: null, name: null, confirmed: false, available: [] }, prices: { league: '', loaded: false } };
  const row = (state) => startupChecks(state, null, 0).find(({ id }) => id === 'league');
  const none = 'Sem liga definida, os itens ficam sem cotação.';
  assert.deepEqual([row(live).label, row(live).ok, row(live).detail], ['Liga não definida', null, none]);
  assert.deepEqual([row({ ...live, league: null }).detail, row({ ...live, prices: null }).detail], [none, none]);
  assert.equal(row({ alive: false, league: null, prices: null }).detail, 'Aguardando o motor…', 'antes do primeiro estado não se sabe da liga');
  const chosen = { ...live, league: { id: ALDUR, name: ALDUR, confirmed: true } };
  assert.equal(row({ ...chosen, prices: { loaded: false } }).detail, 'Ainda sem as cotações do poe.ninja desta liga.');
  assert.equal(row({ ...chosen, prices: { loaded: true } }).detail, 'É desta liga que vêm as cotações.');
});


test('a release appears only when newer than both the running and dismissed versions', async () => {
  const { availableRelease } = await import('../overlay/src/dashboard/releaseNotice.js');
  assert.equal(availableRelease('1.1.16', '1.1.15'), '1.1.16');
  assert.equal(availableRelease('1.1.16', '1.1.15', '1.1.16'), null);
  assert.equal(availableRelease('1.1.17', '1.1.15', '1.1.18'), null);
  assert.equal(availableRelease('1.10.0', '1.1.15', '1.9.99'), '1.10.0');
  for (const invalid of [undefined, '1.1.15', '1.1.16-rc.1', '1.1.16\n', 116, '01.1.16']) {
    assert.equal(availableRelease(invalid, '1.1.15'), null);
  }
});


test('the league notice offers unseen ids once, including after restart and relisting', async () => {
  const { newLeagueNotice } = await import('../overlay/src/dashboard/newLeagueNotice.js');
  const values = new Map();
  const storage = { getItem: (key) => values.get(key) ?? null, setItem: (key, value) => values.set(key, value) };
  const makeList = (list, ...ids) => ({ list, id: 'Standard', available: ids.map((id) => ({ id, name: id })) });
  const first = newLeagueNotice(storage);
  assert.equal(first.observe(makeList('unavailable')), null);
  assert.equal(first.observe(makeList('empty')), null);
  assert.equal(values.size, 0);
  assert.equal(first.observe(makeList('cached', 'Standard', 'Hardcore')), null);
  assert.equal(first.observe(makeList('ok', 'Standard', 'Aldur', 'Hardcore', 'Aldur HC')).id, 'Aldur');
  assert.equal(first.observe(makeList('ok', 'Aldur', 'Aldur HC')).id, 'Aldur');

  const reopened = newLeagueNotice(storage);
  assert.equal(reopened.observe(makeList('ok', 'Aldur', 'Aldur HC')).id, 'Aldur HC');
  reopened.dismiss();
  assert.equal(reopened.observe(makeList('ok', 'Aldur', 'Aldur HC')), null);
  assert.equal(reopened.observe(makeList('empty')), null);
  assert.equal(reopened.observe(makeList('ok', 'Standard', 'Hardcore', 'Aldur', 'Aldur HC')), null);
});
