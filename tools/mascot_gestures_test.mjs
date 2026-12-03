// Testes das regras dos gestos do Breu (overlay/src/mascot-gestures.js) e do frames.json
// gerado por tools/mascot_pixel.js. Rodar: node --test tools/mascot_gestures_test.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import {
  BLINK, BLINK_FRAMES, BLINK_STAGES, EVENT_QUIET_MS, FRAME_COUNT, GESTURES, IDLE_SCHEDULE, LOOPS, MICRO_QUIET_MS, MICRO_SCHEDULE,
  blinkDelay, canInterrupt, cueGesture, frameIndex, gestureMs, gestureSteps, idleAllowed, idleDelay, loopSteps, microAllowed, pickBlink, pickIdleGesture,
  pickWeighted, reducedFrame, transitionGesture,
} from '../overlay/src/mascot-gestures.js';

const FRAMES_JSON = JSON.parse(readFileSync(new URL('../overlay/src/assets/mascot/frames.json', import.meta.url), 'utf8'));

test('todo passo de todo gesto aponta para um quadro do sprite', () => {
  // O número vem do frames.json (quadro novo entra sempre no fim).
  assert.equal(FRAME_COUNT, FRAMES_JSON.frames.length);
  for (const name of Object.keys(GESTURES)) {
    for (const [index, ms] of gestureSteps(name)) {
      assert.ok(Number.isInteger(index) && index >= 0 && index < FRAME_COUNT, `${name}: quadro ${index}`);
      assert.ok(ms > 0);
    }
  }
});

test('os sprites comum e do tema têm um quadro de 24 px por entrada do catálogo', () => {
  for (const name of ['sprite.png', 'mascot-sprite-v12.png']) {
    const png = readFileSync(new URL(`../overlay/src/assets/mascot/${name}`, import.meta.url));
    assert.deepEqual([png.readUInt32BE(16), png.readUInt32BE(20)], [FRAME_COUNT * 24, 24], name);
  }
});

test('os índices antigos do sprite não mudaram (quadro novo só no fim)', () => {
  const pinned = { idle: 0, 'idle-tail-1': 1, 'idle-tail-2': 2, blink: 3, tip: 4, 'tip-tail-1': 5, alert: 6, 'alert-1': 7, sleep: 8, 'sleep-1': 9, happy: 10, 'happy-1': 11,
    ok: 41, 'wake-1': 42 };
  for (const [name, index] of Object.entries(pinned)) assert.equal(frameIndex(name), index, name);
  assert.equal(new Set(FRAMES_JSON.frames).size, FRAMES_JSON.frames.length, 'sem nome repetido');
});

test('pesos das agendas somam 100; a ociosa só nomeia ociosos e a micro só micros', () => {
  for (const [schedule, kind] of [[IDLE_SCHEDULE, 'idle'], [MICRO_SCHEDULE, 'micro']]) {
    assert.equal(Object.values(schedule.weights).reduce((a, b) => a + b, 0), 100);
    for (const name of Object.keys(schedule.weights)) assert.equal(GESTURES[name].kind, kind, name);
  }
});

test('sorteio ponderado sem repetir o último', () => {
  const first = Object.keys(IDLE_SCHEDULE.weights)[0];
  assert.equal(pickIdleGesture(null, () => 0), first);
  assert.notEqual(pickIdleGesture(first, () => 0), first);
  const counts = {};
  let last = null;
  for (let i = 0; i < 2000; i += 1) {
    const name = pickIdleGesture(last, Math.random);
    assert.notEqual(name, last);
    counts[name] = (counts[name] || 0) + 1;
    last = name;
  }
  assert.ok(counts.ear > counts.stretch, 'o mais pesado sai mais');
  // A agenda micro pode repetir (respirar duas vezes seguidas não chama a atenção).
  const micro = Object.keys(MICRO_SCHEDULE.weights)[0];
  assert.equal(pickWeighted(MICRO_SCHEDULE.weights, micro, () => 0, MICRO_SCHEDULE.noRepeat), micro);
  assert.equal(micro, 'breath', 'o micro mais comum é o mais discreto');
});

test('intervalos: ocioso de 20 a 45 s; micro de 4 a 10 s', () => {
  assert.equal(idleDelay(() => 0), IDLE_SCHEDULE.minMs);
  assert.equal(idleDelay(() => 1), IDLE_SCHEDULE.maxMs);
  assert.deepEqual([IDLE_SCHEDULE.minMs, IDLE_SCHEDULE.maxMs], [20_000, 45_000]);
  assert.deepEqual([idleDelay(() => 0, MICRO_SCHEDULE), idleDelay(() => 1, MICRO_SCHEDULE)], [4_000, 10_000]);
});

test('quando o ocioso e o micro podem tocar', () => {
  assert.equal(idleAllowed({ pose: 'idle' }), true);
  assert.equal(microAllowed({ pose: 'idle' }), true);
  for (const extra of [{ pose: 'tip' }, { pose: 'sleep' }, { talking: true }, { calm: true }, { hidden: true }, { reduced: true }, { playing: true }]) {
    assert.equal(idleAllowed({ pose: 'idle', ...extra }), false, JSON.stringify(extra));
    assert.equal(microAllowed({ pose: 'idle', ...extra }), false, JSON.stringify(extra));
  }
  // Depois de um evento: 10 s sem ocioso; a cauda e a respiração voltam em 3 s.
  assert.equal(idleAllowed({ pose: 'idle', sinceEventMs: EVENT_QUIET_MS - 1 }), false);
  assert.equal(microAllowed({ pose: 'idle', sinceEventMs: MICRO_QUIET_MS - 1 }), false);
  assert.equal(microAllowed({ pose: 'idle', sinceEventMs: MICRO_QUIET_MS }), true);
});

test('interrupção: evento > transição > reação > ocioso > micro', () => {
  assert.equal(canInterrupt('tip-wave', 'look'), true);
  assert.equal(canInterrupt('jackpot', 'nod-off'), true);
  assert.equal(canInterrupt('jackpot', 'tip-wave'), true, 'evento corta evento');
  assert.equal(canInterrupt('wake', 'yawn'), true);
  assert.equal(canInterrupt('nod-off', 'tip-wave'), false);
  assert.equal(canInterrupt('look', 'ear'), false, 'ocioso não corta ocioso');
  assert.equal(canInterrupt('look', null), true);
  assert.equal(canInterrupt('pleased', 'look'), true, 'reação corta ocioso');
  assert.equal(canInterrupt('pleased', 'tail-sway'), true);
  assert.equal(canInterrupt('pleased', 'puzzled'), false, 'reação não corta reação');
  assert.equal(canInterrupt('pleased', 'jackpot'), false);
  assert.equal(canInterrupt('look', 'tail-sway'), true, 'ocioso corta micro');
  assert.equal(canInterrupt('tail-sway', 'breath'), false, 'micro nunca corta');
});

test('gesto de cada fala e das transições', () => {
  assert.equal(cueGesture('new-session'), 'session-start');
  assert.equal(cueGesture('stale-baseline'), 'alert-hop');
  assert.equal(cueGesture('capture-pending'), 'alert-hop');
  assert.equal(cueGesture('loss'), 'loss');
  assert.equal(cueGesture('jackpot'), 'jackpot');
  assert.equal(cueGesture('multi-entry'), 'tip-wave');
  assert.equal(transitionGesture('idle', 'sleep'), 'nod-off');
  assert.equal(transitionGesture('sleep', 'tip'), 'wake');
  assert.equal(transitionGesture('idle', 'tip'), null);
});

test('movimento reduzido: pose parada do evento; o resto não toca', () => {
  assert.equal(reducedFrame('tip-wave'), frameIndex('tip'));
  assert.equal(reducedFrame('alert-hop'), frameIndex('alert'));
  assert.equal(reducedFrame('jackpot'), frameIndex('happy'));
  assert.equal(reducedFrame('loss'), frameIndex('ok'));
  // Reações: só as que avisam de algo viram pose; as de enfeite não aparecem.
  assert.equal(reducedFrame('concern'), frameIndex('alert'));
  assert.equal(reducedFrame('puzzled'), frameIndex('tilt'));
  for (const name of ['look', 'tail-sway', 'pleased', 'downcast', 'watch', 'wake']) assert.equal(reducedFrame(name), null, name);
});

test('laços, pálpebras e listas apontam para quadros que existem', () => {
  for (const pose of Object.keys(LOOPS)) for (const [index, ms] of loopSteps(pose)) assert.ok(Number.isInteger(index) && ms > 0, pose);
  for (const pose of ['idle', 'tip', 'alert', 'sleep', 'happy']) assert.ok(Number.isInteger(frameIndex(pose)), `quadro de repouso de ${pose}`);
  assert.equal(LOOPS.idle, undefined, 'parado não tem laço: quem mexe é a agenda micro');
  assert.equal(LOOPS.alert.once, true);
  for (const name of FRAMES_JSON.blinkFrames) assert.ok(Number.isInteger(frameIndex(name)), name);
  assert.ok(BLINK_FRAMES.has('idle') && BLINK_FRAMES.has('tip') && !BLINK_FRAMES.has('happy') && !BLINK_FRAMES.has('sleep'));
  for (const kind of Object.values(BLINK.kinds)) for (const [stage, ms] of kind.steps) assert.ok(stage >= 0 && stage <= BLINK_STAGES && ms > 0);
});

test('piscar: mais raro e só simples no mapa', () => {
  assert.equal(blinkDelay(() => 0), BLINK.minMs);
  assert.equal(blinkDelay(() => 1), BLINK.maxMs);
  assert.ok(blinkDelay(() => 0, true) > blinkDelay(() => 0));
  const kinds = new Set();
  for (let i = 0; i < 400; i += 1) {
    kinds.add(pickBlink(Math.random));
    assert.equal(pickBlink(Math.random, true), 'single');
  }
  assert.deepEqual([...kinds].sort(), ['double', 'single', 'slow']);
});

test('tempos: nenhum quadro some rápido demais', () => {
  for (const [name, gesture] of Object.entries(GESTURES)) {
    for (const [frame, ms] of gesture.steps) assert.ok(ms >= 50, `${name}: ${frame} por ${ms} ms (menos de 3 quadros de tela)`);
    // Micro é pequeno: até ~1,6 s. Reação: até 2 s.
    if (gesture.kind === 'micro') assert.ok(gestureMs(name) <= 1_600, name);
    if (gesture.kind === 'react') assert.ok(gestureMs(name) <= 2_000, name);
  }
});

test('easing por quadros: intermediário passa rápido, extremo segura; pulo com antecipação e assentamento', () => {
  const sway = Object.fromEntries(GESTURES['tail-sway-r'].steps);
  for (const between of ['tail-r1', 'tail-r2', 'tail-r3', 'tail-r4']) assert.ok(sway[between] <= 90 && sway[between] * 2.5 <= sway['idle-tail-1'], between);
  // Comemoração: agacha antes de subir, segura no alto e amortece ao pousar.
  assert.deepEqual(GESTURES.jackpot.steps.slice(0, 5).map(([frame]) => frame), ['jump-1', 'jump-2', 'jump-3', 'jump-4', 'jump-5']);
  const ms = Object.fromEntries(GESTURES.jackpot.steps.slice(0, 5));
  assert.ok(ms['jump-3'] > ms['jump-2'] && ms['jump-3'] > ms['jump-4'], 'o alto do pulo segura mais que a subida e a descida');
  assert.ok(ms['jump-1'] >= 100 && ms['jump-5'] >= 80, 'antecipação e pouso têm tempo de ser vistos');
});
