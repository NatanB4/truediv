// Breu player: determines which sprite frame is on screen at each moment, and which
// eyelid stage. Pure state machine with no DOM or Vue: clock and random draw are injected
// (tests in tools/mascot_player_test.mjs). Mascot.vue just wires the props here and renders.
//
// Layers, from subtlest to most prominent:
//   rest or state loop < micro (tail, breathing) < idle < reaction < transition < event.
// In a map (`calm`) and with reduced motion, none of that plays: just the still pose. In maps Breu
// still blinks. With reduced motion, the eyelids remain still.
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
 * @param onFrame (index) => void — frame to show.
 * @param onBlink (stage) => void — 0 = eye open, 1..N = eyelid stage.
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
  let holding = false; // still pose for an event, with reduced motion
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
  // No animation: in a map, reduced motion, or hidden window.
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
    // The eyelid only applies over an open eye in its default position.
    if (blinkStage && !BLINK_FRAMES.has(frameName(index))) {
      clearTimer(blinkTimer);
      setBlink(0);
      scheduleBlink();
    }
  }

  // ---- Rest: still frame for the pose, or its loop ----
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

  // ---- Gestures ----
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
  // Cut off the current gesture and discard the queue.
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
    // Micro does not touch the idle schedule (otherwise idle gestures would never come).
    if (kind !== 'micro') {
      clearTimer(idleTimer);
      idleTimer = null;
    }
    if (kind === 'event' || kind === 'react') lastEventAt = now();
    // Reduced motion: events and warnings become still poses for ~3 s and the rest does not play.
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

  // ---- Schedules: idle (rare) and micro (tail, breathing) ----
  function scheduleIdle() {
    clearTimer(idleTimer);
    idleTimer = null;
    if (stopped || flags.reduced) return;
    idleTimer = setTimer(() => {
      idleTimer = null;
      // An active micro gesture does not prevent it: idle interrupts it.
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

  // ---- Blinking: eyelids overlaid on the frame, without stopping the current animation ----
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

  // After a pose or condition changes, cut off what no longer applies and return to the appropriate rest state.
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
    // Initial state (on mount). `cue`: gesture for an event that just happened.
    start(initialPose, initialFlags = {}, cue = null) {
      pose = initialPose;
      Object.assign(flags, initialFlags);
      scheduleBlink();
      if (!(cue && play(cue))) rest();
    },
    // Pose change and/or new gesture requested. The transition comes before the event.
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
        // Reduced motion stops blinking immediately; in maps it becomes rarer.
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
    // The preview plays any gesture directly.
    play,
    stop() {
      stopped = true;
      for (const timer of [stepTimer, idleTimer, microTimer, blinkTimer]) clearTimer(timer);
    },
    state: () => ({ pose, playing, frame: frame == null ? null : frameName(frame), blink: blinkStage }),
  };
}
