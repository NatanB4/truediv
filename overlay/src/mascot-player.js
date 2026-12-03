// Tocador do Breu: decide, a cada instante, qual quadro do sprite está na tela e qual estágio
// das pálpebras. Máquina de estados pura, sem DOM nem Vue: o relógio e o sorteio vêm de fora
// (testes em tools/mascot_player_test.mjs). O Mascot.vue só liga as props aqui e pinta.
//
// Camadas, da mais discreta para a mais chamativa:
//   repouso ou laço do estado < micro (cauda, respiração) < ocioso < reação < transição < evento.
// No mapa (`calm`) e com movimento reduzido nada disso toca: só a pose parada. No mapa o Breu
// ainda pisca. Com movimento reduzido, as pálpebras ficam paradas.
import {
  BLINK,
  BLINK_FRAMES,
  GESTURES,
  LOOPS,
  MICRO_SCHEDULE,
  REDUCED_HOLD_MS,
  blinkDelay,
  canInterrupt,
  frameIndex,
  frameName,
  gestureSteps,
  idleAllowed,
  idleDelay,
  loopSteps,
  microAllowed,
  pickBlink,
  pickIdleGesture,
  pickWeighted,
  reducedFrame,
  transitionGesture,
} from './mascot-gestures.js';

const noop = () => {};
const PASSIVE = new Set(['idle', 'micro']);

/**
 * @param onFrame (índice) => void — quadro a mostrar.
 * @param onBlink (estágio) => void — 0 = olho aberto, 1..N = estágio das pálpebras.
 */
export function createMascotPlayer({
  onFrame = noop,
  onBlink = noop,
  random = Math.random,
  now = Date.now,
  setTimer = setTimeout,
  clearTimer = clearTimeout,
} = {}) {
  const flags = { calm: false, talking: false, reduced: false, hidden: false, still: null };
  let pose = 'idle';
  let playing = null;
  let holding = false; // pose parada de um evento, com movimento reduzido
  let queue = [];
  let frame = null;
  let blinkStage = 0;
  let lastIdle = null;
  let lastEventAt = -Infinity;
  let stepTimer = null;
  let idleTimer = null;
  let microTimer = null;
  let blinkTimer = null;
  let stopped = false;

  const kindOf = (name) => GESTURES[name]?.kind;
  // Sem animação: mapa, movimento reduzido ou janela escondida.
  const quiet = () => flags.reduced || flags.calm || flags.hidden;
  const context = () => ({ pose, ...flags, playing: Boolean(playing), sinceEventMs: now() - lastEventAt });

  function setBlink(stage) {
    if (stage === blinkStage) return;
    blinkStage = stage;
    onBlink(stage);
  }
  function show(index) {
    frame = index;
    onFrame(index);
    // A pálpebra só vale sobre olho aberto no lugar padrão.
    if (blinkStage && !BLINK_FRAMES.has(frameName(index))) {
      clearTimer(blinkTimer);
      setBlink(0);
      scheduleBlink();
    }
  }

  // ---- Repouso: quadro parado da pose, ou o laço dela ----
  function rest() {
    clearTimer(stepTimer);
    playing = null;
    holding = false;
    if (stopped) return;
    const still = flags.still ? frameIndex(flags.still) : null;
    const steps = still != null || quiet() ? [] : loopSteps(pose);
    if (!steps.length) {
      show(still ?? frameIndex(pose) ?? 0);
    } else {
      let at = 0;
      const tick = () => {
        if (at >= steps.length) {
          if (LOOPS[pose].once) return show(frameIndex(pose));
          at = 0;
        }
        const [index, ms] = steps[at];
        at += 1;
        show(index);
        stepTimer = setTimer(tick, ms);
      };
      tick();
    }
    if (idleTimer == null) scheduleIdle();
    scheduleMicro();
  }

  // ---- Gestos ----
  function next() {
    while (queue.length) if (play(queue.shift())) return;
    rest();
  }
  function finish() {
    clearTimer(stepTimer);
    playing = null;
    holding = false;
    next();
  }
  // Corta o gesto que está tocando e descarta a fila.
  function cut() {
    clearTimer(stepTimer);
    playing = null;
    holding = false;
    queue = [];
  }

  function play(name) {
    if (stopped || !GESTURES[name]) return false;
    if (playing && !canInterrupt(name, playing)) return false;
    const kind = kindOf(name);
    clearTimer(stepTimer);
    clearTimer(microTimer);
    playing = null;
    holding = false;
    // O micro não mexe na agenda dos ociosos (senão eles nunca chegariam).
    if (kind !== 'micro') {
      clearTimer(idleTimer);
      idleTimer = null;
    }
    if (kind === 'event' || kind === 'react') lastEventAt = now();
    // Movimento reduzido: evento e aviso viram pose parada por ~3 s e o resto não toca.
    if (flags.reduced || flags.calm) {
      const still = flags.reduced && !flags.calm ? reducedFrame(name) : null;
      if (still == null) {
        next();
        return true;
      }
      playing = name;
      holding = true;
      show(still);
      stepTimer = setTimer(finish, REDUCED_HOLD_MS);
      return true;
    }
    const steps = gestureSteps(name);
    playing = name;
    let at = 0;
    const tick = () => {
      if (at >= steps.length) return finish();
      const [index, ms] = steps[at];
      at += 1;
      show(index);
      stepTimer = setTimer(tick, ms);
    };
    tick();
    return true;
  }

  // ---- Agendas: ocioso (raro) e micro (cauda, respiração) ----
  function scheduleIdle() {
    clearTimer(idleTimer);
    idleTimer = null;
    if (stopped || flags.reduced) return;
    idleTimer = setTimer(() => {
      idleTimer = null;
      // Um micro tocando não impede: o ocioso corta.
      const busy = Boolean(playing) && kindOf(playing) !== 'micro';
      if (!idleAllowed({ ...context(), playing: busy })) return scheduleIdle();
      lastIdle = pickIdleGesture(lastIdle, random);
      play(lastIdle);
    }, idleDelay(random));
  }
  function scheduleMicro() {
    clearTimer(microTimer);
    if (stopped || flags.reduced) return;
    microTimer = setTimer(
      () => {
        if (!microAllowed(context())) return scheduleMicro();
        play(pickWeighted(MICRO_SCHEDULE.weights, null, random, MICRO_SCHEDULE.noRepeat));
      },
      idleDelay(random, MICRO_SCHEDULE),
    );
  }

  // ---- Piscar: pálpebras por cima do quadro, sem parar o que estiver tocando ----
  function scheduleBlink() {
    clearTimer(blinkTimer);
    if (stopped || flags.reduced) return;
    blinkTimer = setTimer(
      () => {
        const open = !flags.hidden && !flags.still && frame != null && BLINK_FRAMES.has(frameName(frame));
        if (!open) return scheduleBlink();
        const steps = BLINK.kinds[pickBlink(random, flags.calm)].steps;
        let at = 0;
        const tick = () => {
          if (at >= steps.length) {
            setBlink(0);
            return scheduleBlink();
          }
          const [stage, ms] = steps[at];
          at += 1;
          setBlink(stage);
          blinkTimer = setTimer(tick, ms);
        };
        tick();
      },
      blinkDelay(random, flags.calm),
    );
  }

  // Depois de mudar a pose ou uma condição: corta o que não cabe mais e volta ao repouso certo.
  function settle() {
    if (playing) {
      const passiveOff = PASSIVE.has(kindOf(playing)) && (pose !== 'idle' || flags.talking || quiet());
      const quietOff = (flags.reduced && !holding) || flags.calm;
      if (!passiveOff && !quietOff) return;
      cut();
    }
    rest();
  }

  return {
    // Estado inicial (ao montar). `cue`: gesto de um evento que acabou de acontecer.
    start(initialPose, initialFlags = {}, cue = null) {
      pose = initialPose;
      Object.assign(flags, initialFlags);
      scheduleBlink();
      if (!(cue && play(cue))) rest();
    },
    // Troca de pose e/ou gesto novo pedido. A transição vem antes do evento.
    update(nextPose, cue = null) {
      const names = [];
      const transition = transitionGesture(pose, nextPose);
      if (transition) names.push(transition);
      if (cue) names.push(cue);
      pose = nextPose;
      if (!names.length) return settle();
      queue = names.slice(1);
      if (!play(names[0]) && !playing) next();
    },
    setFlags(patch) {
      const changed = Object.keys(patch).filter((key) => flags[key] !== patch[key]);
      if (!changed.length) return;
      Object.assign(flags, patch);
      if (changed.includes('reduced') || changed.includes('calm')) {
        // Movimento reduzido para o piscar na hora; no mapa ele fica mais raro.
        clearTimer(blinkTimer);
        setBlink(0);
        scheduleBlink();
      }
      if (flags.reduced) {
        clearTimer(idleTimer);
        clearTimer(microTimer);
        idleTimer = null;
      }
      settle();
    },
    // A pré-visualização toca qualquer gesto direto.
    play,
    stop() {
      stopped = true;
      for (const timer of [stepTimer, idleTimer, microTimer, blinkTimer]) clearTimer(timer);
    },
    state: () => ({ pose, playing, frame: frame == null ? null : frameName(frame), blink: blinkStage }),
  };
}
