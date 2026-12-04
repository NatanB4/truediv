// Tests for the logic of Breu's speech (overlay/src/mascot.js) and silent reactions
// (overlay/src/mascot-reactions.js). Run: node --test tools/mascot_test.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  DEFAULT_CONFIG, emptyMemory, markIgnored, markRead, mascotPose, nextTip, tipDuration, tipStillValid,
} from '../overlay/src/mascot.js';
import { REACTION_GAP_MS, emptyReactionMemory, nextReaction } from '../overlay/src/mascot-reactions.js';
import { TIP_LINE_KEYS } from '../overlay/src/mascot-texts.js';
import { setLanguage, t } from '../overlay/src/i18n/index.js';
import ptBR from '../overlay/src/i18n/pt-BR/mascot.js';
import en from '../overlay/src/i18n/en/mascot.js';
import ja from '../overlay/src/i18n/ja/mascot.js';
import { languageRegistry } from '../overlay/src/i18n/languages.js';

const T0 = 1_000_000;
const GAP = DEFAULT_CONFIG.minGapMs;
const base = (extra = {}) => ({
  alive: true, location: 'hideout', runs: [], current: null, session_info: { id: 1, name: 'Sessão 1' }, ...extra,
});
const run = (extra = {}) => ({ active: true, number: 1, started_at: 'r1', entries: 1, stale_entries: [], incomplete: false, ...extra });
// Active run with the player back in the Hideout (no bubble appears on the map).
const inMap = (runExtra = {}, extra = {}) => base({ location: 'hideout', runs: [{}], current: run(runExtra), ...extra });

test('primeiro estado: não anuncia a sessão que já estava aberta; base do loot sim', () => {
  const { tip } = nextTip(base(), emptyMemory(), { now: T0 });
  assert.equal(tip.kind, 'loot-base');
  assert.equal(tip.pose, 'tip');
  assert.ok(TIP_LINE_KEYS['loot-base'].some((key) => t(key) === tip.text));
  assert.equal(tip.expiresAt, T0 + tipDuration(tip.text));
});

test('cada fala do Breu vem da chave do gatilho no idioma ativo', (context) => {
  context.after(() => setLanguage('pt-BR'));
  const inputs = {
    'loot-base': [base()],
    'stale-baseline': [inMap({ stale_entries: [1] }), { mode: 'minimal' }],
    'multi-entry': [inMap({ entries: 2 })],
    'inventory-unread': [inMap({ incomplete: true })],
    'new-session': [base()],
    'inventory-full': [base({ runs: [{}], free_cells: 1, free_cells_at: 'r1' })],
    jackpot: [base({ runs: [{}] }), { mapResult: { key: 'r1', outcome: 'jackpot' } }],
    loss: [base({ runs: [{}] }), { mapResult: { key: 'r1', outcome: 'loss' } }],
  };
  for (const { code: locale, catalog } of languageRegistry.filter(({ complete }) => complete)) {
    setLanguage(locale);
    for (const [kind, keys] of Object.entries(TIP_LINE_KEYS)) {
      const [state, options] = inputs[kind];
      for (const [index, key] of keys.entries()) {
        const { tip } = nextTip(state, { ...emptyMemory(), primed: kind === 'new-session' }, { ...options, now: T0, random: () => (index + 0.5) / keys.length });
        assert.equal(tip.kind, kind);
        assert.ok(catalog[key], key);
        assert.equal(tip.text, catalog[key]);
        if (locale !== 'pt-BR') assert.ok([...tip.text].length <= 60, key);
      }
    }
  }
});

test('trocar o idioma muda a próxima fala e mantém a regra de não repetir a variação', (context) => {
  context.after(() => setLanguage('pt-BR'));
  setLanguage('pt-BR');
  const kind = 'stale-baseline';
  const options = { mode: 'minimal', random: () => 0 };
  const first = nextTip(inMap({ stale_entries: [1] }), emptyMemory(), { ...options, now: T0 });
  assert.equal(first.tip.text, ptBR[TIP_LINE_KEYS[kind][0]]);
  setLanguage('en');
  const second = nextTip(inMap({ started_at: 'r2', stale_entries: [1] }), first.memory, { ...options, now: T0 + GAP });
  assert.equal(second.tip.text, en[TIP_LINE_KEYS[kind][1]]);
  setLanguage('ja');
  const third = nextTip(inMap({ started_at: 'r3', stale_entries: [1] }), second.memory, { ...options, now: T0 + GAP * 2 });
  assert.equal(third.tip.text, ja[TIP_LINE_KEYS[kind][0]]);
});

test('base do loot respeita lootTipDismissed e some depois do primeiro mapa', () => {
  assert.equal(nextTip(base(), emptyMemory(), { now: T0, lootTipDismissed: true }).tip, null);
  assert.equal(nextTip(base({ runs: [{}] }), emptyMemory(), { now: T0 }).tip, null);
});

test('prioridade e sem fila: só o mais importante fala, o resto é descartado', () => {
  const state = inMap({ entries: 2, stale_entries: [2], incomplete: true });
  const first = nextTip(state, emptyMemory(), { now: T0 });
  assert.equal(first.tip.kind, 'inventory-unread');
  assert.equal(first.tip.pose, 'alert');
  assert.equal(nextTip(state, first.memory, { now: T0 + GAP * 2 }).tip, null, 'base velha e entradas não voltam');
});

test('base velha vence várias entradas', () => {
  assert.equal(nextTip(inMap({ entries: 2, stale_entries: [2] }), emptyMemory(), { now: T0 }).tip.kind, 'stale-baseline');
});

test('intervalo mínimo de 90 s descarta a fala; jackpot é exceção', () => {
  const first = nextTip(inMap({ started_at: 'a', entries: 2 }), emptyMemory(), { now: T0 });
  assert.equal(first.tip.kind, 'multi-entry');
  const blocked = nextTip(inMap({ started_at: 'b', entries: 2 }), first.memory, { now: T0 + GAP - 1 });
  assert.equal(blocked.tip, null);
  assert.equal(nextTip(inMap({ started_at: 'b', entries: 2 }), blocked.memory, { now: T0 + GAP }).tip, null, 'descartada, não adiada');
  const jackpot = nextTip(base({ runs: [{}] }), first.memory, { now: T0 + 1, mapResult: { key: 'a', outcome: 'jackpot' } });
  assert.equal(jackpot.tip.kind, 'jackpot');
  assert.equal(jackpot.tip.pose, 'happy');
});

test('várias entradas: só na segunda entrada', () => {
  assert.equal(nextTip(inMap({ entries: 3 }), emptyMemory(), { now: T0 }).tip, null);
});

test('mesmo gatilho no máximo uma vez por mapa', () => {
  const first = nextTip(inMap({ stale_entries: [1] }), emptyMemory(), { now: T0 });
  assert.equal(nextTip(inMap({ entries: 3, stale_entries: [1, 3] }), first.memory, { now: T0 + GAP }).tip, null);
  const other = nextTip(inMap({ started_at: 'r2', stale_entries: [1] }), first.memory, { now: T0 + GAP });
  assert.equal(other.tip.kind, 'stale-baseline');
});

test('prejuízo: 1 fala a cada 3 mapas no prejuízo, com pose parado', () => {
  let memory = emptyMemory();
  const said = [];
  for (let i = 1; i <= 7; i += 1) {
    const result = nextTip(base({ runs: [{}] }), memory, { now: T0 + i * GAP, mapResult: { key: `m${i}`, outcome: 'loss' } });
    memory = result.memory;
    if (result.tip) {
      said.push(i);
      assert.equal(result.tip.pose, 'idle');
    }
  }
  assert.deepEqual(said, [1, 4, 7]);
});

test('não repete a última variação do gatilho', () => {
  let memory = emptyMemory();
  let last = null;
  for (let i = 0; i < 6; i += 1) {
    // random fixed at 0: without the rule, the first line would always play.
    const result = nextTip(inMap({ started_at: `s${i}`, stale_entries: [1] }), memory, { now: T0 + i * GAP, random: () => 0, mode: 'minimal' });
    memory = result.memory;
    assert.notEqual(result.tip.text, last);
    last = result.tip.text;
  }
});

test('sessão nova depois do primeiro estado; sessão antiga reativada não fala', () => {
  const first = nextTip(base({ runs: [{}] }), emptyMemory(), { now: T0 });
  assert.equal(first.tip, null);
  const fresh = nextTip(base({ session_info: { id: 2, name: 'Noite' } }), first.memory, { now: T0 + 1, lootTipDismissed: true });
  assert.equal(fresh.tip.kind, 'new-session');
  assert.equal(nextTip(base({ runs: [{}, {}] }), fresh.memory, { now: T0 + GAP * 2 }).tip, null);
});

test('aviso ignorado 2 vezes seguidas fica calado até o fim da sessão', () => {
  let memory = emptyMemory();
  ['a', 'b'].forEach((key, i) => {
    const result = nextTip(inMap({ started_at: key, incomplete: true }), memory, { now: T0 + i * GAP });
    assert.equal(result.tip.silent, false);
    memory = markIgnored(result.memory, 'inventory-unread');
  });
  const silent = nextTip(inMap({ started_at: 'c', incomplete: true }), memory, { now: T0 + 10 * GAP });
  assert.equal(silent.tip.silent, true);
  assert.equal(silent.tip.text, '');
  assert.equal(silent.tip.pose, 'alert', 'a pose ainda aparece');
  // Closing the bubble resets it; so does a new session.
  assert.equal(markRead(memory, 'inventory-unread').ignored['inventory-unread'], 0);
  const newSession = nextTip(inMap({ started_at: 'd', incomplete: true }, { session_info: { id: 9 } }), silent.memory, { now: T0 + 20 * GAP });
  assert.equal(newSession.tip.silent, false);
});

test('tipo escondido e mascote desligado descartam; revelação na tela adia', () => {
  const state = inMap({ incomplete: true });
  assert.equal(nextTip(state, emptyMemory(), { now: T0, muted: { 'inventory-unread': true } }).tip, null);
  const off = nextTip(state, emptyMemory(), { now: T0, enabled: false });
  assert.equal(off.tip, null);
  assert.equal(nextTip(state, off.memory, { now: T0 + 1 }).tip, null, 'religar não despeja falas velhas');
  const busy = nextTip(state, emptyMemory(), { now: T0, busy: true });
  assert.equal(busy.tip, null);
  assert.equal(nextTip(state, busy.memory, { now: T0 + 1 }).tip.kind, 'inventory-unread');
});

test('modo mínimo: só avisos, jackpot e sessão nova', () => {
  assert.equal(nextTip(inMap({ entries: 2 }), emptyMemory(), { now: T0, mode: 'minimal' }).tip, null);
  assert.equal(nextTip(inMap({ stale_entries: [1] }), emptyMemory(), { now: T0, mode: 'minimal' }).tip.kind, 'stale-baseline');
});

test('números configuráveis', () => {
  const first = nextTip(inMap({ started_at: 'a', entries: 2 }), emptyMemory(), { now: T0, config: { minGapMs: 1000, tipTtlMs: 2000, tipCharMs: 0 } });
  assert.equal(first.tip.expiresAt, T0 + 2000);
  assert.equal(nextTip(inMap({ started_at: 'b', entries: 2 }), first.memory, { now: T0 + 1000, config: { minGapMs: 1000, afterSpeechMs: 1000 } }).tip.kind, 'multi-entry');
});

test('motor parado não fala', () => {
  assert.equal(nextTip({ ...base(), alive: false }, emptyMemory(), { now: T0 }).tip, null);
});

test('validade do balão', () => {
  const state = inMap({ incomplete: true });
  const { tip } = nextTip(state, emptyMemory(), { now: T0 });
  assert.equal(tipStillValid(tip, state, T0 + 1), true);
  assert.equal(tipStillValid(tip, state, tip.expiresAt - 1), true);
  assert.equal(tipStillValid(tip, state, tip.expiresAt), false, 'expirou');
  assert.equal(tipStillValid(tip, inMap({ started_at: 'r2' }), T0 + 1), false, 'outra run');
});

test('pose do mascote', () => {
  assert.equal(mascotPose({ tip: { pose: 'alert' } }), 'alert');
  assert.equal(mascotPose({ tip: { pose: 'tip' }, happy: true }), 'tip');
  assert.equal(mascotPose({ happy: true }), 'happy');
  assert.equal(mascotPose({ idleSeconds: 300 }), 'sleep');
  assert.equal(mascotPose({ alive: false }), 'sleep');
  assert.equal(mascotPose({ idleSeconds: 10 }), 'idle');
});

test('base do loot pelo campo do motor: na primeira leitura, uma vez por sessão', () => {
  const before = nextTip(base({ baseline_read_at: null }), emptyMemory(), { now: T0 });
  assert.equal(before.tip, null, 'sem leitura ainda');
  const read = nextTip(base({ baseline_read_at: '2026-11-25T22:00:00Z' }), before.memory, { now: T0 + 1, lootTipDismissed: true });
  assert.equal(read.tip.kind, 'loot-base', 'o campo do motor vale mesmo com a dica antiga dispensada');
  assert.equal(nextTip(base({ baseline_read_at: '2026-11-25T22:00:00Z' }), read.memory, { now: T0 + GAP }).tip, null);
  const other = base({ baseline_read_at: '2026-11-25T23:00:00Z', session_info: { id: 2 } });
  assert.equal(nextTip(other, read.memory, { now: T0 + GAP * 2 }).tip.kind, 'new-session', 'sessão nova vem antes');
});

test('a confirmação da primeira base some quando ela deixa de valer', () => {
  const state = base({ baseline_read_at: '2026-11-25T22:00:00Z', capture: { phase: 'base' } });
  const { tip } = nextTip(state, emptyMemory(), { now: T0 });
  assert.equal(tip.kind, 'loot-base');
  const invalid = { ...state, capture: { phase: 'pending', reason: 'no_base' } };
  assert.equal(nextTip(invalid, emptyMemory(), { now: T0 }).tip, null);
  assert.equal(tipStillValid(tip, invalid, T0 + 1), false);
});

test('sessão nova e, 3 s depois, a primeira leitura: só a sessão nova fala (1 fala a cada 10 min)', () => {
  const first = nextTip(base({ runs: [{}], baseline_read_at: 'x' }), emptyMemory(), { now: T0 });
  const fresh = nextTip(base({ session_info: { id: 2 }, baseline_read_at: null }), first.memory, { now: T0 + 1 });
  assert.equal(fresh.tip.kind, 'new-session');
  const read = nextTip(base({ session_info: { id: 2 }, baseline_read_at: 'y' }), fresh.memory, { now: T0 + 3001 });
  assert.equal(read.tip, null);
});

test('base velha fora do mínimo: só a pose, a faixa em texto já avisa', () => {
  const { tip } = nextTip(inMap({ stale_entries: [1] }), emptyMemory(), { now: T0 });
  assert.equal(tip.silent, true);
  assert.equal(tip.pose, 'alert');
  assert.equal(nextTip(inMap({ stale_entries: [1] }), emptyMemory(), { now: T0, mode: 'minimal' }).tip.silent, false);
});

test('jackpot sai com a revelação na tela fora do mínimo; no mínimo não fala', () => {
  const jackpot = { key: 'a', outcome: 'jackpot' };
  const state = base({ runs: [{}] });
  assert.equal(nextTip(state, emptyMemory(), { now: T0, busy: true, mapResult: jackpot }).tip.kind, 'jackpot');
  assert.equal(nextTip(state, emptyMemory(), { now: T0, mode: 'compact', busy: true, mapResult: jackpot }).tip.kind, 'jackpot');
  assert.equal(nextTip(state, emptyMemory(), { now: T0, mode: 'minimal', mapResult: jackpot }).tip, null);
});

test('resultado do mapa da sessão anterior não fala na sessão nova', () => {
  const first = nextTip(base({ runs: [{}] }), emptyMemory(), { now: T0 });
  const next = nextTip(base({ session_info: { id: 2 } }), first.memory, { now: T0 + 1, lootTipDismissed: true, mapResult: { key: 'm1', outcome: 'loss' } });
  assert.equal(next.tip.kind, 'new-session');
  assert.equal(next.memory.lossSeq, 0);
});

test('fala calada não espera nem ocupa o intervalo entre falas', () => {
  const tip = nextTip(inMap({ started_at: 'a', entries: 2 }), emptyMemory(), { now: T0 });
  assert.equal(tip.tip.kind, 'multi-entry');
  const silent = nextTip(inMap({ started_at: 'b', stale_entries: [1] }), tip.memory, { now: T0 + 1000 });
  assert.equal(silent.tip.silent, true);
  assert.equal(silent.tip.pose, 'alert');
  assert.equal(silent.memory.lastAt, T0, 'não reinicia o intervalo');
});

test('no mapa nenhum balão: aviso só como pose, uma vez; a fala sai na volta ao Hideout', () => {
  const mapState = (extra) => base({ location: 'map', runs: [{}], current: run({ entries: 2, incomplete: true, ...extra }) });
  const inside = nextTip(mapState(), emptyMemory(), { now: T0 });
  assert.equal(inside.tip.silent, true);
  assert.equal(inside.tip.pose, 'alert');
  assert.equal(inside.tip.text, '');
  assert.equal(nextTip(mapState(), inside.memory, { now: T0 + 1 }).tip, null, 'a pose não repete');
  const back = nextTip(inMap({ entries: 2, incomplete: true }), inside.memory, { now: T0 + 2 });
  assert.equal(back.tip.kind, 'inventory-unread', 'guardada, não perdida');
  assert.equal(back.tip.silent, false);
  for (const mode of ['extended', 'compact', 'minimal']) {
    const tip = nextTip(base({ location: 'map', runs: [{}], current: run({ entries: 2, stale_entries: [2] }) }), emptyMemory(), { now: T0, mode }).tip;
    assert.equal(tip.text, '', `sem texto no mapa (${mode})`);
  }
});

test('intervalo de 10 min; o jackpot não conta nele', () => {
  assert.equal(DEFAULT_CONFIG.minGapMs, 600_000);
  const jackpot = nextTip(base({ runs: [{}] }), emptyMemory(), { now: T0, mapResult: { key: 'a', outcome: 'jackpot' } });
  assert.equal(jackpot.memory.lastAt, null);
  // But the bubble needs a pause: a tip does not immediately follow speech, but can appear after 1 min.
  const soon = nextTip(inMap({ started_at: 'a', entries: 2 }), jackpot.memory, { now: T0 + 6_000 });
  assert.equal(soon.tip, null, 'dica 6 s depois do jackpot: descartada');
  assert.equal(nextTip(inMap({ started_at: 'b', entries: 2 }), soon.memory, { now: T0 + DEFAULT_CONFIG.afterSpeechMs }).tip.kind, 'multi-entry');
  // A warning does not wait for the pause.
  assert.equal(nextTip(inMap({ started_at: 'c', incomplete: true }), jackpot.memory, { now: T0 + 6_000 }).tip.silent, false);
});

test('inventário quase cheio: no Hideout, até o limiar, uma vez por leitura', () => {
  const full = (free, at = 'r1', extra = {}) => base({ runs: [{}], free_cells: free, free_cells_at: at, ...extra });
  const first = nextTip(full(4), emptyMemory(), { now: T0 });
  assert.equal(first.tip.kind, 'inventory-full');
  assert.equal(first.tip.pose, 'alert');
  assert.equal(nextTip(full(4), first.memory, { now: T0 + GAP }).tip, null, 'mesma leitura não repete');
  assert.equal(nextTip(full(3, 'r2'), first.memory, { now: T0 + 1000 }).tip, null, 'respeita o intervalo');
  assert.equal(nextTip(full(3, 'r3'), first.memory, { now: T0 + GAP }).tip.kind, 'inventory-full');
  assert.equal(nextTip(full(7), emptyMemory(), { now: T0 }).tip, null, 'acima do limiar padrão (6)');
  assert.equal(nextTip(full(7), emptyMemory(), { now: T0, config: { freeCellsLimit: 8 } }).tip.kind, 'inventory-full');
  assert.equal(nextTip(full(2, 'r3', { location: 'map' }), emptyMemory(), { now: T0 }).tip, null, 'no mapa não');
  assert.equal(nextTip(full(null), emptyMemory(), { now: T0 }).tip, null, 'sem leitura');
});

test('jackpot na revelação e, quando ela sai, o inventário quase cheio', () => {
  const state = base({ runs: [{}], free_cells: 2, free_cells_at: 'r1' });
  const jackpot = nextTip(state, emptyMemory(), { now: T0, busy: true, mapResult: { key: 'm', outcome: 'jackpot' } });
  assert.equal(jackpot.tip.kind, 'jackpot');
  assert.equal(nextTip(state, jackpot.memory, { now: T0 + 6000 }).tip.kind, 'inventory-full');
});

test('tempo do balão: 5 s, mais tempo de leitura para a fala comprida, até 8 s', () => {
  assert.equal(tipDuration('x'.repeat(30)), 5_000);
  assert.equal(tipDuration('x'.repeat(60)), 6_500);
  assert.equal(tipDuration('x'.repeat(400)), DEFAULT_CONFIG.tipMaxMs);
  assert.equal(tipDuration(''), DEFAULT_CONFIG.tipTtlMs);
});

test('dica recente não cala aviso: barrado pelo intervalo, ele aparece como pose (o texto do overlay explica)', () => {
  const tip = nextTip(inMap({ started_at: 'a', entries: 2 }), emptyMemory(), { now: T0 });
  assert.equal(tip.tip.kind, 'multi-entry');
  const unread = nextTip(inMap({ started_at: 'b', incomplete: true }), tip.memory, { now: T0 + 60_000 });
  assert.equal(unread.tip.kind, 'inventory-unread');
  assert.equal(unread.tip.silent, true);
  assert.equal(unread.tip.pose, 'alert');
  assert.equal(unread.memory.lastAt, T0, 'a pose não ocupa o intervalo');
  // After the interval, the same warning speaks again on another map.
  assert.equal(nextTip(inMap({ started_at: 'c', incomplete: true }), unread.memory, { now: T0 + GAP }).tip.silent, false);
  // A nearly full inventory has no overlay text: a silent "!" would be confusing, so it is discarded.
  const full = base({ runs: [{}], free_cells: 2, free_cells_at: 'r1' });
  assert.equal(nextTip(full, tip.memory, { now: T0 + 60_000 }).tip, null);
});

test('teto por sessão: várias entradas fala no máximo 2 vezes; sessão nova zera', () => {
  let memory = emptyMemory();
  const said = [];
  for (let i = 0; i < 5; i += 1) {
    const result = nextTip(inMap({ started_at: `m${i}`, entries: 2 }), memory, { now: T0 + i * GAP });
    memory = result.memory;
    said.push(result.tip?.kind ?? null);
  }
  assert.deepEqual(said, ['multi-entry', 'multi-entry', null, null, null]);
  const other = nextTip(inMap({ started_at: 'n', entries: 2 }, { session_info: { id: 2 } }), memory, { now: T0 + 9 * GAP, lootTipDismissed: true });
  assert.equal(other.tip.kind, 'multi-entry');
});

// ---- Silent reactions (mascot-reactions.js) ----
const hideout = (capture, runExtra = {}, extra = {}) => base({ runs: [{}], current: run(runExtra), capture, ...extra });
const primed = () => nextReaction(base({ runs: [{}] }), emptyReactionMemory(), { now: T0 }).memory;

test('reações: o que já estava assim ao abrir o app não é novidade', () => {
  const first = nextReaction(hideout({ phase: 'failed', reason: 'no_focus' }), emptyReactionMemory(), { now: T0 });
  assert.equal(first.reaction, null);
  assert.equal(nextReaction(hideout({ phase: 'failed', reason: 'no_focus' }), first.memory, { now: T0 + 1 }).reaction, null);
});

test('loot bom: o mapa ficou no lucro, uma vez por mapa, depois que a revelação sai', () => {
  const done = hideout({ phase: 'done', at: 't1', gained: 3 }, { profit_divine: 0.4 });
  const busy = nextReaction(done, primed(), { now: T0, busy: true });
  assert.equal(busy.reaction, null, 'espera a revelação');
  const free = nextReaction(done, busy.memory, { now: T0 + 3_000 });
  assert.equal(free.reaction.gesture, 'pleased');
  assert.equal(nextReaction(hideout({ phase: 'done', at: 't2', gained: 1 }, { profit_divine: 0.9 }), free.memory, { now: T0 + GAP }).reaction, null, 'mesmo mapa: não repete');
  // Map at a loss or jackpot (already celebrated): no reaction.
  assert.equal(nextReaction(hideout({ phase: 'done', at: 't1' }, { profit_divine: -0.2 }), primed(), { now: T0 }).reaction, null);
  assert.equal(nextReaction(done, primed(), { now: T0, celebrated: ['r1'] }).reaction, null);
});

test('reações só no Hideout: no mapa esperam; com balão na tela também', () => {
  const failed = { phase: 'failed', reason: 'grid_timeout', at: 't1' };
  const inside = nextReaction(hideout(failed, {}, { location: 'map' }), primed(), { now: T0 });
  assert.equal(inside.reaction, null);
  const talking = nextReaction(hideout(failed), inside.memory, { now: T0 + 1, talking: true });
  assert.equal(talking.reaction, null);
  const back = nextReaction(hideout(failed), talking.memory, { now: T0 + 2 });
  assert.equal(back.reaction.gesture, 'concern', 'guardada, não perdida');
  assert.equal(nextReaction(hideout(failed), back.memory, { now: T0 + GAP }).reaction, null, 'uma vez por ocorrência');
});

test('captura pendente e base incompleta: volta sem leitura assusta; base suja só intriga', () => {
  const pending = nextReaction(hideout({ phase: 'pending', return_pending: true, at: 't1' }), primed(), { now: T0 });
  assert.equal(pending.reaction.gesture, 'concern');
  for (const reason of ['mouse_over_items', 'unread_items', 'blank_cells']) {
    assert.equal(nextReaction(hideout({ phase: 'pending', reason, at: 't1' }), primed(), { now: T0 }).reaction.gesture, 'puzzled', reason);
  }
  // No baseline before the map: the "inventário não lido" line already covers this; no reaction here.
  assert.equal(nextReaction(hideout({ phase: 'pending', reason: 'no_base' }), primed(), { now: T0 }).reaction, null);
});

test('run ruim sem fala: orelhas baixas uma vez; mascote desligado descarta', () => {
  const state = base({ runs: [{}, {}] });
  const sad = nextReaction(state, primed(), { now: T0, lossKey: 'm1' });
  assert.equal(sad.reaction.gesture, 'downcast');
  assert.equal(nextReaction(state, sad.memory, { now: T0 + GAP, lossKey: 'm1' }).reaction, null);
  const off = nextReaction(state, primed(), { now: T0, lossKey: 'm2', enabled: false });
  assert.equal(off.reaction, null);
  assert.equal(nextReaction(state, off.memory, { now: T0 + 1, lossKey: 'm2' }).reaction, null, 'religar não despeja reação velha');
});

test('uma reação por vez e 20 s entre elas; a volta sem leitura fura; olhar a leitura não conta', () => {
  const watch = nextReaction(hideout({ phase: 'reading' }), primed(), { now: T0 });
  assert.equal(watch.reaction.gesture, 'watch');
  assert.equal(watch.memory.lastAt, null);
  const glad = nextReaction(hideout({ phase: 'done', at: 't1' }, { profit_divine: 1 }), watch.memory, { now: T0 + 2_000 });
  assert.equal(glad.reaction.gesture, 'pleased', 'logo depois de olhar a leitura');
  const soon = nextReaction(hideout({ phase: 'pending', reason: 'blank_cells', at: 't2' }), glad.memory, { now: T0 + REACTION_GAP_MS - 1 });
  assert.equal(soon.reaction, null, 'descartada, sem fila');
  const urgent = nextReaction(hideout({ phase: 'failed', reason: 'no_icons', at: 't3' }), soon.memory, { now: T0 + REACTION_GAP_MS - 1 });
  assert.equal(urgent.reaction.gesture, 'concern');
  // Reading the return while the previous reveal is still on screen: do not look afterward.
  const late = nextReaction(hideout({ phase: 'reading' }, { entries: 2 }), primed(), { now: T0, busy: true });
  assert.equal(nextReaction(hideout({ phase: 'reading' }, { entries: 2 }), late.memory, { now: T0 + 1 }).reaction, null);
});
