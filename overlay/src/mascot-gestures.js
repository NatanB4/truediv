// Gestos do Breu: regras puras, sem DOM (testes em
// tools/mascot_gestures_test.mjs). Os quadros, os tempos e as agendas vêm do frames.json,
// gerado por tools/mascot_pixel.js. Quem toca é o mascot-player.js.
import FRAMES from './assets/mascot/frames.json' with { type: 'json' };

export const FRAME_COUNT = FRAMES.frames.length;
export const GESTURES = FRAMES.gestures;
// Laço de cada estado (o `idle` não tem: fica parado e a agenda `micro` mexe de vez em quando).
export const LOOPS = FRAMES.loops;
// Quadros em que as pálpebras podem piscar por cima (cabeça no lugar, olhos abertos).
export const BLINK_FRAMES = new Set(FRAMES.blinkFrames || []);
export const BLINK_STAGES = FRAMES.blinkStages;
export const BLINK = FRAMES.blink;
export const IDLE_SCHEDULE = FRAMES.idleSchedule;
export const MICRO_SCHEDULE = FRAMES.microSchedule;
const FRAME_INDEX = Object.fromEntries(FRAMES.frames.map((name, index) => [name, index]));
// Sem gesto ocioso logo depois de um evento; o micro (cauda, respiração) volta antes.
export const EVENT_QUIET_MS = 10_000;
export const MICRO_QUIET_MS = 3_000;
// Movimento reduzido: o evento vira pose parada por ~3 s. Das reações, só as que avisam de algo
// (captura pendente, base incompleta); as outras são enfeite e não aparecem.
export const REDUCED_HOLD_MS = 3_000;
const REDUCED_FRAME = { 'tip-wave': 'tip', 'session-start': 'tip', 'alert-hop': 'alert', jackpot: 'happy', loss: 'ok', concern: 'alert', puzzled: 'tilt' };
// Prioridade de interrupção: evento > transição > reação > ocioso > micro.
const RANK = { event: 4, transition: 3, react: 2, idle: 1, micro: 0 };
const rank = (name) => RANK[GESTURES[name]?.kind] ?? -1;

// Duração total do gesto (ms).
export function gestureMs(name) {
  return (GESTURES[name]?.steps || []).reduce((sum, [, ms]) => sum + ms, 0);
}

// Passos com o índice do quadro no sprite: [[índice, ms], ...].
const indexed = (steps) => (steps || []).map(([frame, ms]) => [FRAME_INDEX[frame], ms]);
export function gestureSteps(name) {
  return indexed(GESTURES[name]?.steps);
}
export function loopSteps(pose) {
  return indexed(LOOPS[pose]?.steps);
}

export function frameIndex(name) {
  return FRAME_INDEX[name];
}

export function frameName(index) {
  return FRAMES.frames[index];
}

// Quadro parado no lugar do gesto com movimento reduzido (null = a pose já basta).
export function reducedFrame(name) {
  return name in REDUCED_FRAME ? FRAME_INDEX[REDUCED_FRAME[name]] : null;
}

// Gesto de evento para a fala que acabou de abrir.
export function cueGesture(kind) {
  if (kind === 'new-session') return 'session-start';
  if (kind === 'inventory-unread' || kind === 'stale-baseline' || kind === 'inventory-full' || kind === 'capture-pending') return 'alert-hop';
  if (kind === 'jackpot') return 'jackpot';
  if (kind === 'loss') return 'loss';
  return 'tip-wave';
}

// Transição pela troca de pose: dormir e acordar.
export function transitionGesture(from, to) {
  if (to === 'sleep' && from !== 'sleep') return 'nod-off';
  if (from === 'sleep' && to !== 'sleep') return 'wake';
  return null;
}

// Um gesto novo pode cortar o que está tocando? Evento e transição cortam o que for igual ou
// menor; reação e ocioso só cortam o que for menor; micro nunca corta nada.
export function canInterrupt(next, current) {
  if (!current) return true;
  const a = rank(next);
  const b = rank(current);
  return a >= RANK.transition ? a >= b : a > b;
}

// Pode agendar gesto ocioso agora?
export function idleAllowed({ pose, talking = false, calm = false, hidden = false, reduced = false, playing = false, sinceEventMs = Infinity }) {
  return pose === 'idle' && !talking && !calm && !hidden && !reduced && !playing && sinceEventMs >= EVENT_QUIET_MS;
}

// E o micro (cauda, respiração)? As mesmas condições, com espera menor depois de um evento.
export function microAllowed({ sinceEventMs = Infinity, ...rest }) {
  return idleAllowed({ ...rest, sinceEventMs: Infinity }) && sinceEventMs >= MICRO_QUIET_MS;
}

export function idleDelay(random = Math.random, schedule = IDLE_SCHEDULE) {
  return schedule.minMs + random() * (schedule.maxMs - schedule.minMs);
}

// Sorteio ponderado, sem repetir o último quando `noRepeat`.
export function pickWeighted(weights, last = null, random = Math.random, noRepeat = false) {
  const entries = Object.entries(weights).filter(([name]) => !(noRepeat && name === last));
  const total = entries.reduce((sum, [, weight]) => sum + weight, 0);
  let roll = random() * total;
  for (const [name, weight] of entries) {
    roll -= weight;
    if (roll < 0) return name;
  }
  return entries[entries.length - 1][0];
}

export function pickIdleGesture(last = null, random = Math.random, schedule = IDLE_SCHEDULE) {
  return pickWeighted(schedule.weights, last, random, schedule.noRepeat);
}

// Piscar: intervalo até a próxima piscada (mais raro no mapa) e o tipo (simples, dupla, lenta).
export function blinkDelay(random = Math.random, calm = false) {
  const [min, max] = calm ? [BLINK.calmMinMs, BLINK.calmMaxMs] : [BLINK.minMs, BLINK.maxMs];
  return min + random() * (max - min);
}

// No mapa só a piscada simples: nada de chamar a atenção.
export function pickBlink(random = Math.random, calm = false) {
  if (calm) return 'single';
  return pickWeighted(Object.fromEntries(Object.entries(BLINK.kinds).map(([name, kind]) => [name, kind.weight])), null, random);
}
