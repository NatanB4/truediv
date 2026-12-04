// Tests for Breu's animation player (overlay/src/mascot-player.js), with fake clock and random selection.
// Run: node --test tools/mascot_player_test.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { BLINK, GESTURES, IDLE_SCHEDULE, LOOPS, MICRO_SCHEDULE, REDUCED_HOLD_MS, gestureMs } from '../overlay/src/mascot-gestures.js';
import { createMascotPlayer } from '../overlay/src/mascot-player.js';

// Fake clock: timers fire in order when time advances.
function setup({ random = () => 0 } = {}) {
  let time = 0;
  let seq = 0;
  const timers = new Map();
  const log = { frames: [], blinks: [], gestures: new Set() };
  const player = createMascotPlayer({
    random,
    now: () => time,
    setTimer: (fn, ms) => (timers.set((seq += 1), { at: time + ms, fn }), seq),
    clearTimer: (id) => timers.delete(id),
    onFrame: () => {
      const { frame, playing } = player.state();
      log.frames.push(frame);
      if (playing) log.gestures.add(playing);
    },
    onBlink: (stage) => log.blinks.push(stage),
  });
  const advance = (ms) => {
    const until = time + ms;
    for (;;) {
      const due = [...timers].filter(([, timer]) => timer.at <= until).sort((a, b) => a[1].at - b[1].at || a[0] - b[0])[0];
      if (!due) break;
      timers.delete(due[0]);
      time = due[1].at;
      due[1].fn();
    }
    time = until;
  };
  return { player, log, advance, clear: () => Object.assign(log, { frames: [], blinks: [], gestures: new Set() }) };
}
const framesOf = (name) => GESTURES[name].steps.map(([frame]) => frame);
const FIRST_MICRO = Object.keys(MICRO_SCHEDULE.weights)[0];
const FIRST_IDLE = Object.keys(IDLE_SCHEDULE.weights)[0];

test('parado: quadro de repouso, sem laço; a cauda só mexe quando a agenda micro chama', () => {
  const { player, log, advance } = setup();
  player.start('idle');
  advance(MICRO_SCHEDULE.minMs - 1);
  assert.deepEqual(log.frames, ['idle'], 'nenhuma troca de quadro antes do primeiro micro');
  advance(1);
  assert.equal(player.state().playing, FIRST_MICRO);
  advance(gestureMs(FIRST_MICRO));
  assert.deepEqual(log.frames, ['idle', ...framesOf(FIRST_MICRO), 'idle']);
  assert.equal(player.state().playing, null);
});

test('piscar: pálpebras por cima, em estágios, sem parar o que toca', () => {
  const { player, log, advance } = setup();
  player.start('idle');
  advance(BLINK.minMs);
  assert.equal(player.state().blink, 1);
  advance(1_000);
  assert.deepEqual(log.blinks, [...BLINK.kinds.single.steps.map(([stage]) => stage), 0]);
  assert.equal(player.state().blink, 0);
});

test('o micro não adia o ocioso: ele chega no tempo dele e corta o micro', () => {
  const { player, advance } = setup();
  player.start('idle');
  advance(IDLE_SCHEDULE.minMs);
  assert.equal(player.state().playing, FIRST_IDLE);
  advance(gestureMs(FIRST_IDLE));
  assert.equal(player.state().playing, null);
  assert.equal(player.state().frame, 'idle');
});

test('no mapa: só a pose parada, sem micro, ocioso, laço nem transição; pisca mais raro', () => {
  const { player, log, advance, clear } = setup();
  player.start('idle', { calm: true });
  advance(BLINK.calmMinMs - 1);
  assert.deepEqual(log.blinks, [], 'piscar mais raro no mapa');
  advance(60_000);
  assert.deepEqual(new Set(log.frames), new Set(['idle']), 'nenhum gesto em um minuto de mapa');
  assert.ok(log.blinks.length > 0, 'ainda pisca');
  clear();
  // Silent alert on a map: change the pose without the little hop or blinking exclamation mark.
  player.update('alert', 'alert-hop');
  assert.deepEqual(log.frames, ['alert']);
  advance(5_000);
  assert.deepEqual(new Set(log.frames), new Set(['alert']));
  // Going to sleep and waking up: switch directly.
  clear();
  player.update('sleep');
  assert.deepEqual(log.frames, ['sleep']);
  advance(10_000);
  assert.deepEqual(new Set(log.frames), new Set(['sleep']), 'sem o laço do sono');
});

test('volta ao Hideout: o laço e as agendas recomeçam', () => {
  const { player, log, advance, clear } = setup();
  player.start('tip', { calm: true });
  advance(3_000);
  assert.deepEqual(new Set(log.frames), new Set(['tip']));
  clear();
  player.setFlags({ calm: false });
  advance(LOOPS.tip.steps[0][1]);
  assert.deepEqual(log.frames.slice(0, 2), LOOPS.tip.steps.map(([frame]) => frame));
});

test('movimento reduzido: evento vira pose parada por 3 s; nada mais se mexe', () => {
  const { player, log, advance, clear } = setup();
  player.start('idle', { reduced: true });
  advance(120_000);
  assert.deepEqual(log.frames, ['idle'], 'sem micro, ocioso nem laço');
  assert.deepEqual(log.blinks, [], 'sem piscar');
  clear();
  player.update('happy', 'jackpot');
  assert.deepEqual(log.frames, ['happy']);
  advance(REDUCED_HOLD_MS);
  assert.equal(player.state().playing, null);
  clear();
  player.update('idle', 'loss');
  assert.deepEqual(log.frames, ['ok'], 'prejuízo: a pose `ok` no lugar do gesto');
  advance(REDUCED_HOLD_MS);
  assert.equal(player.state().frame, 'idle');
  // A transition and reaction switch directly to the target pose.
  clear();
  player.update('sleep');
  assert.deepEqual(log.frames, ['sleep']);
  player.update('idle', 'pleased');
  assert.deepEqual(log.frames, ['sleep', 'idle']);
  assert.equal(player.state().playing, null);
});

test('ligar o movimento reduzido no meio corta o gesto e para as agendas; desligar retoma', () => {
  const { player, log, advance, clear } = setup();
  player.start('tip');
  player.update('tip', 'tip-wave');
  advance(100);
  assert.equal(player.state().playing, 'tip-wave');
  player.setFlags({ reduced: true });
  assert.equal(player.state().playing, null);
  assert.equal(player.state().frame, 'tip');
  clear();
  advance(60_000);
  assert.deepEqual(log.frames, []);
  assert.deepEqual(log.blinks, []);
  player.setFlags({ reduced: false });
  advance(LOOPS.tip.steps[0][1]);
  assert.ok(log.frames.includes('tip-tail-1'), 'o laço da dica volta');
  advance(BLINK.maxMs);
  assert.ok(log.blinks.length > 0, 'volta a piscar');
});

test('interrupção: evento corta micro e ocioso; reação corta micro mas não evento', () => {
  const { player, advance } = setup();
  player.start('idle');
  advance(MICRO_SCHEDULE.minMs + 10);
  assert.equal(player.state().playing, FIRST_MICRO);
  player.update('idle', 'pleased');
  assert.equal(player.state().playing, 'pleased');
  player.update('happy', 'jackpot');
  assert.equal(player.state().playing, 'jackpot');
  player.update('happy', 'pleased');
  assert.equal(player.state().playing, 'jackpot', 'reação não corta evento');
  advance(gestureMs('jackpot'));
  assert.equal(player.state().playing, null);
  // After the gesture, the state loop.
  assert.equal(player.state().frame, 'happy');
});

test('laços: a dica alterna; o alerta pisca a exclamação uma vez e para', () => {
  const { player, log, advance, clear } = setup();
  player.start('alert');
  advance(10_000);
  assert.deepEqual(log.frames, [...LOOPS.alert.steps.map(([frame]) => frame), 'alert']);
  clear();
  player.update('sleep');
  advance(gestureMs('nod-off'));
  assert.equal(player.state().playing, null);
  assert.equal(player.state().frame, 'sleep', 'o laço do sono começa quando o cochilo acaba');
  clear();
  const cycle = LOOPS.sleep.steps.reduce((sum, [, ms]) => sum + ms, 0);
  advance(cycle * 2 - 1);
  assert.deepEqual(log.frames, [...LOOPS.sleep.steps, ...LOOPS.sleep.steps].map(([frame]) => frame).slice(1));
});

test('acordar vem antes do evento', () => {
  const { player, advance } = setup();
  player.start('sleep');
  player.update('tip', 'tip-wave');
  assert.equal(player.state().playing, 'wake');
  advance(gestureMs('wake'));
  assert.equal(player.state().playing, 'tip-wave');
  advance(gestureMs('tip-wave'));
  assert.equal(player.state().playing, null);
});

test('balão aberto: o micro para e não volta enquanto durar a fala', () => {
  const { player, log, advance, clear } = setup();
  player.start('idle');
  advance(MICRO_SCHEDULE.minMs + 10);
  assert.equal(player.state().playing, FIRST_MICRO);
  player.setFlags({ talking: true });
  assert.equal(player.state().playing, null);
  clear();
  advance(60_000);
  assert.deepEqual(log.frames, []);
});

test('a pálpebra some quando o quadro deixa de ter o olho aberto no lugar', () => {
  const { player, advance } = setup();
  player.start('idle');
  advance(BLINK.minMs);
  assert.equal(player.state().blink, 1);
  player.update('happy', 'jackpot'); // happy eyes: no eyelid overlay
  assert.equal(player.state().blink, 0);
});

test('quadro parado do guia (`still`) fica no lugar do laço e do micro', () => {
  const { player, log, advance } = setup();
  player.start('idle', { still: 'ok', talking: true });
  advance(60_000);
  assert.deepEqual(log.frames, ['ok']);
  assert.deepEqual(log.blinks, []);
});

test('parado de verdade: num minuto de Hideout, o Breu fica no quadro de repouso na maior parte do tempo', () => {
  // Varied deterministic random selection (LCG) for a typical minute.
  let seed = 7;
  const random = () => ((seed = (seed * 1664525 + 1013904223) % 4294967296), seed / 4294967296);
  const { player, log, advance } = setup({ random });
  player.start('idle');
  let moving = 0;
  for (let t = 0; t < 60_000; t += 50) {
    advance(50);
    if (player.state().playing) moving += 50;
  }
  assert.ok(moving / 60_000 < 0.4, `em movimento ${Math.round((moving / 60_000) * 100)}% do tempo`);
  assert.ok(log.gestures.size >= 2, 'e sem repetir sempre o mesmo gesto');
});
