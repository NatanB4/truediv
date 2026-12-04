// Parts of the Maps view tests (tools/period_totals_checks.mjs): the naive sum, a fake engine that follows the contract in
// truediv/period_totals.py, and the real view (useRunHistory.js) without a display.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { combineConfidence } from '../overlay/src/confidence.js';
import { initialLive } from '../overlay/src/dashboard/liveState.js';
import { useSessions } from '../overlay/src/dashboard/sessions.js';
import { useRunHistory } from '../overlay/src/dashboard/useRunHistory.js';
import { mergeLoot } from '../overlay/src/quotes.js';

const { effectScope, reactive, ref } = createRequire(new URL('../overlay/package.json', import.meta.url))('vue');
export const LIMIT = 500;
const T0 = Date.parse('2026-11-01T12:00:00Z');
export const iso = (minute) => new Date(T0 + minute * 60000).toISOString();
const keys = (runs) => runs.map((r) => `${r.started_at}|${r.seed}`);
export const near = (found, expected, text) => assert.ok(Math.abs(found - expected) < 1e-6, `${text}: ${found} em vez de ${expected}`);

export function random(seed) {
  let n = seed;
  return (limit) => ((n = (n * 1103515245 + 12345) % 2147483648), Math.floor((n / 2147483648) * limit));
}

// The naive sum: one map at a time.
export function naive(maps) {
  const sum = { maps: 0, gross: 0, cost: 0, loot: 0, deaths: 0, seconds: 0, firm: 0, firmSeconds: 0, counted: 0, left: 0, level: null };
  for (const m of maps) {
    sum.maps += 1;
    for (const [from, to] of [
      ['loot_divine', 'gross'],
      ['cost_divine', 'cost'],
      ['profit_divine', 'loot'],
      ['deaths', 'deaths'],
      ['seconds', 'seconds'],
    ])
      sum[to] += m[from];
    if (m.state === 'waiting') continue;
    const unknown = m.state === 'partial' || m.confidence.level === 'unknown';
    sum[unknown ? 'left' : 'counted'] += 1;
    if (unknown) continue;
    if (sum.level !== 'approx') sum.level = m.confidence.level;
    sum.firm += m.profit_divine;
    sum.firmSeconds += m.seconds;
  }
  return sum;
}

const confidenceOf = (loot, level) => ({
  level,
  firm_share: 1,
  loot_divine: loot,
  firm_divine: level === 'firm' ? loot : loot / 2,
  reasons: level === 'firm' ? [] : [{ code: level === 'approx' ? 'unpriced' : 'no_base', count: 2 }],
});

// Fake engine: sessions with maps, the active session, the map in progress, and the two messages the screen receives.
export class Motor {
  constructor(limit = LIMIT) {
    Object.assign(this, { limit, sessions: new Map(), active: null, minute: 0 });
  }
  session(id) {
    if (!this.sessions.has(id)) this.sessions.set(id, []);
    this.active = id;
    return this;
  }
  get runs() {
    return this.sessions.get(this.active);
  }
  get open() {
    return this.runs.find((m) => m.active) || null;
  }
  add(count = 1, build = () => ({})) {
    for (let i = 0; i < count; i += 1) {
      this.minute += 10;
      const extra = { loot_divine: 1, cost_divine: 0, deaths: 1, seconds: 300, state: 'confirmed', active: false, league: 'Aldur', ...build(this.runs.length) };
      // One in eight maps read has "?" for profit (more than half the loot has no price): exclude it from Div/h.
      const read = this.minute % 80 === 0 ? 'unknown' : extra.loot_divine % 2 ? 'firm' : 'approx';
      const level = extra.state === 'partial' ? 'unknown' : read;
      this.runs.push({ number: this.runs.length + 1, seed: this.minute, started_at: iso(this.minute), name: 'Pit', level, ...extra });
    }
    return this;
  }
  enter(level) {
    this.close();
    const build = { active: true, state: 'waiting', loot_divine: 0, cost_divine: 0.125, deaths: 0, seconds: 1 };
    return this.add(1, () => (level ? { ...build, level } : build));
  }
  back(loot) {
    Object.assign(this.open, { state: 'confirmed', loot_divine: this.open.loot_divine + loot });
    return this;
  }
  again() {
    Object.assign(this.open, { state: 'waiting', entries: 2 });
    return this;
  }
  close() {
    if (this.open) Object.assign(this.open, { active: false, state: this.open.state === 'waiting' ? 'partial' : this.open.state });
    return this;
  }
  row(m) {
    const items = [{ id: 'divine', name: 'Divine', quantity: 1, unit: m.loot_divine, total: m.loot_divine, unpriced: 0, recorded: false }];
    const loot = m.loot_divine ? items : [];
    return { ...m, loot, profit_divine: m.loot_divine - m.cost_divine, confidence: confidenceOf(m.loot_divine, m.level) };
  }
  chosen(session, since = null) {
    const maps = session === 'all' ? [...this.sessions.values()].flat() : this.sessions.get(session) || [];
    return maps.filter((m) => since === null || m.started_at >= since).map((m) => this.row(m));
  }
  state() {
    const runs = this.runs.slice(-30).reverse();
    return { type: 'state', session_info: { id: this.active }, runs: runs.map((m) => this.row(m)), current: runs[0] ? this.row(runs[0]) : null, stats: {} };
  }
  history(session = this.active, range = 'all', since = null) {
    const maps = this.chosen(session, since).sort((a, b) => (a.started_at < b.started_at ? 1 : -1));
    const open = maps.find((m) => m.active) || null;
    const closed = naive(maps.filter((m) => m !== open));
    const states = { waiting: 0, partial: 0, confirmed: 0 };
    for (const m of maps) if (m !== open) states[m.state] += 1;
    const totals = {
      runs: closed.maps,
      loot_divine: closed.loot,
      gross_divine: closed.gross,
      cost_divine: closed.cost,
      deaths: closed.deaths,
      map_seconds: closed.seconds,
      rate_divine: closed.firm,
      rate_map_seconds: closed.firmSeconds,
      coverage: { ...states, counted: closed.counted, left_out: closed.left },
      rate_level: closed.level,
      confidence: combineConfidence(maps.filter((m) => m !== open)),
      open,
      active: this.active,
      known: this.runs.length,
    };
    const older = maps.slice(this.limit);
    const leagues = [...new Set(older.map((m) => m.league))].map((league) => ({ league, maps: older.filter((m) => m.league === league).length }));
    const rows = maps.slice(0, this.limit);
    const extra = { maps: older.length, loot: older.flatMap((m) => m.loot), leagues };
    return { type: 'history', range, session, runs: rows, total: maps.length, totals, older: extra };
  }
}

// The Maps view without a display: live state, sessions, and real history.
// `whole`: the entire active session in view ("All" period), when the screen also shows Div/h including Hideout.
export function screen(t, { choice = 'active', range = 'all', whole = false } = {}) {
  const live = reactive(initialLive());
  const mapsRange = ref(range);
  const asked = [];
  const scope = effectScope();
  const view = scope.run(() => {
    const api = { command: (cmd, extra) => asked.push({ cmd, ...extra }) };
    const sessions = useSessions(api, live);
    sessions.choice.value = choice;
    return { sessions, history: useRunHistory(api, live, sessions, mapsRange, ref(whole)) };
  });
  t.after(() => scope.stop());
  const feed = (...messages) => {
    for (const message of messages) {
      if (message.type === 'state') Object.assign(live, message, { alive: true });
      else view.history.onHistory(message);
    }
    return view.history;
  };
  return { ...view, live, mapsRange, asked, feed };
}

// Everything the screen shows, checked against the naive sum of the real maps.
export function assertShows(history, maps, text = '') {
  const expected = naive(maps);
  const shown = history.totals.value;
  assert.equal(history.waiting.value, false, `${text}: esperando o motor`);
  assert.equal(shown.count, expected.maps, `${text}: contagem`);
  for (const field of ['gross', 'cost', 'loot', 'deaths', 'seconds']) near(shown[field], expected[field], `${text}: ${field}`);
  near(shown.average, expected.maps ? expected.seconds / expected.maps : 0, `${text}: média`);
  near(shown.coverage.profit, expected.firm, `${text}: lucro dos que entram na taxa`);
  near(shown.rateSeconds, expected.firmSeconds, `${text}: tempo dos que entram na taxa`);
  if (expected.firmSeconds >= 60) near(shown.perHour, expected.firm / (expected.firmSeconds / 3600), `${text}: Div/h`);
  else assert.equal(shown.perHour, null, `${text}: sem tempo, a taxa não existe`);
  assert.deepEqual([shown.coverage.counted, shown.leftOut, shown.rateLevel], [expected.counted, expected.left, expected.level], `${text}: marca da taxa`);
  const by = (state) => maps.filter((m) => m.state === state).length;
  assert.deepEqual(
    [shown.coverage.confirmed, shown.coverage.partial, shown.coverage.waiting],
    ['confirmed', 'partial', 'waiting'].map(by),
    `${text}: cobertura`,
  );
  const points = history.cumulative.value;
  if (points.length) near(points[points.length - 1].value, expected.loot, `${text}: fim do gráfico`);
  for (let i = 1; i < points.length; i += 1) {
    near(points[i].value - points[i - 1].value, history.runs.value[points.length - 1 - i].profit_divine, `${text}: degrau ${i} do gráfico`);
  }
  assert.equal(history.historyTotal.value, expected.maps, `${text}: total do aviso`);
  const listed = keys(history.runs.value);
  assert.equal(new Set(listed).size, listed.length, `${text}: mapa repetido na lista`);
  const loot = mergeLoot(history.runs.value).reduce((sum, item) => sum + item.total, 0);
  near(loot, expected.gross, `${text}: painel de loot`);
  // The map awaiting a return is not final yet; its uncertainty counts.
  const combined = combineConfidence(maps.filter((m) => m.state !== 'waiting' || ['approx', 'unknown'].includes(m.confidence.level)));
  assert.equal(history.confidence.value?.level, combined?.level, `${text}: confiança`);
  assert.deepEqual(history.confidence.value?.maps, combined?.maps, `${text}: mapas por nível`);
  assert.deepEqual(history.confidence.value?.reasons, combined?.reasons, `${text}: motivos`);
  if (combined) near(history.confidence.value.firm_divine, combined.firm_divine, `${text}: parte firme`);
}
