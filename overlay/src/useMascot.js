// Wire pure logic (mascot.js and mascot-reactions.js) to Vue: keep memory, decide which line and
// silent reaction to show on each state change, close the bubble on time, and compute the pose. Used in App.vue.
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue';
import { cueGesture } from './mascot-gestures.js';
import { FREE_CELLS_MAX } from './settings.js';
import { DEFAULT_CONFIG, emptyMemory, markIgnored, markRead, mascotPose, nextTip, tipStillValid } from './mascot.js';
import { emptyReactionMemory, nextReaction } from './mascot-reactions.js';
import { mascotVisible } from './mascot-visibility.js';

const TICK_MS = 1_000;

/**
 * @param getState  () => engine state (App.vue's reactive `state`).
 * @param settings  ref for Breu's settings.
 * @param context   () => current overlay ({ mode, busy }).
 * @param options   { config (partial DEFAULT_CONFIG), clock: () => ms }.
 */
export function useMascot(getState, settings, context = () => ({}), options = {}) {
  const config = { ...DEFAULT_CONFIG, ...options.config };
  const clock = options.clock || (() => Date.now());
  const tip = shallowRef(null);
  // Speech or reaction gesture: { gesture, key, at }.
  const cue = shallowRef(null);
  const happyUntil = ref(0);
  const now = ref(clock());
  let memory = emptyMemory();
  let lastActivity = clock();
  // The map result arrives when the reveal settles, while it is still on screen: wait until it disappears.
  let pendingResult = null;
  // Silent reactions (good loot, bad run, pending capture, incomplete baseline).
  let reactions = emptyReactionMemory();
  let unspokenLoss = null; // map at a loss that did not get the consolation line
  const celebrated = new Set(); // jackpot maps: they already celebrated
  let held = false; // mouse over bubble: the line does not expire
  const enabled = computed(() => mascotVisible(settings.value, getState().session_info?.id));

  // Near-full inventory threshold (dashboard settings), from 0 to FREE_CELLS_MAX.
  const freeCellsLimit = () => {
    const value = Number(settings.value.freeCellsLimit);
    return Number.isFinite(value) && settings.value.freeCellsLimit !== '' ? Math.min(FREE_CELLS_MAX, Math.max(0, Math.round(value))) : config.freeCellsLimit;
  };

  function decide() {
    now.value = clock();
    const { mode = 'extended', busy = false } = context();
    // Jackpot plays with the reveal outside minimal mode; the rest waits for the reveal to leave.
    // Map result waits for Hideout (no speech in a map).
    const ready = pendingResult && getState().location !== 'map' && (!busy || (pendingResult.outcome === 'jackpot' && mode !== 'minimal'));
    const mapResult = ready ? pendingResult : null;
    if (mapResult) pendingResult = null;
    const result = nextTip(getState(), memory, {
      now: now.value,
      config: { ...config, freeCellsLimit: freeCellsLimit() },
      enabled: enabled.value,
      muted: settings.value.mascotMuted,
      lootTipDismissed: settings.value.lootTipDismissed,
      mode,
      busy,
      mapResult,
    });
    memory = result.memory;
    // A muted line (pose only) does not remove an open bubble from the screen.
    if (result.tip?.silent && tip.value?.text) return;
    if (mapResult?.outcome === 'loss' && result.tip?.kind !== 'loss') unspokenLoss = mapResult.key;
    if (result.tip) {
      tip.value = result.tip;
      held = false; // new bubble: mouse is not over it yet
      cue.value = { gesture: cueGesture(result.tip.kind), key: result.tip.key, at: now.value };
      lastActivity = now.value;
    }
    react();
  }

  // Silent reaction: Hideout only, with no bubble or reveal on screen, never with Breu muted.
  function react() {
    const result = nextReaction(getState(), reactions, {
      now: now.value,
      enabled: enabled.value,
      busy: Boolean(context().busy),
      talking: Boolean(tip.value),
      lossKey: unspokenLoss,
      celebrated: [...celebrated],
    });
    reactions = result.memory;
    if (unspokenLoss != null && reactions.seen[`downcast:${unspokenLoss}`]) unspokenLoss = null;
    if (result.reaction) cue.value = { gesture: result.reaction.gesture, key: `react:${result.reaction.key}`, at: now.value };
  }

  // Clock: close the expired bubble (disappearing on its own counts as "ignored") and update sleep state.
  // While the mouse is over the bubble, time does not expire: the reader does not lose the line. This lasts
  // up to 20 s and never applies in a map (a missed `mouseleave` cannot leave the bubble stuck on screen).
  function tick() {
    now.value = clock();
    if (tip.value) {
      const holding = held && tip.value.text && getState().location !== 'map' && now.value - tip.value.shownAt < config.holdMaxMs;
      const at = holding ? Math.min(now.value, tip.value.expiresAt - 1) : now.value;
      if (!tipStillValid(tip.value, getState(), at)) {
        // Only lines the player saw (with a bubble) count as ignored.
        if (at >= tip.value.expiresAt && !tip.value.silent) memory = markIgnored(memory, tip.value.kind);
        tip.value = null;
      }
    }
    react(); // the reaction that was waiting for the bubble or reveal to disappear
  }

  // Engine activity (location, map, entries, session) wakes the mascot and can trigger speech.
  // Separate sources: Vue compares items individually. A getter that returned a new array would fire on
  // every engine `state` (~1 s), resetting the sleep clock.
  watch(
    [
      () => getState().alive,
      () => getState().location,
      () => getState().current?.started_at,
      () => getState().current?.entries,
      () => getState().current?.incomplete,
      () => getState().current?.stale_entries?.length,
      () => getState().session_info?.id,
      () => getState().runs?.length,
      () => getState().baseline_read_at,
      () => getState().free_cells_at,
      // Inventory capture: reading, read, pending, or failed (silent reactions).
      () => getState().capture?.phase,
      () => getState().capture?.reason,
      () => getState().capture?.return_pending,
      () => getState().capture?.at,
    ],
    (_, before) => {
      lastActivity = clock();
      detectLoss(before);
      tick();
      decide();
    },
  );
  watch(
    () => Boolean(context().busy),
    (busy) => {
      if (!busy) decide();
    },
  );
  watch(
    enabled,
    (on) => {
      if (!on) {
        tip.value = null;
        cue.value = null;
        happyUntil.value = 0;
        pendingResult = null;
      }
    },
    { flush: 'sync' },
  );
  const timer = setInterval(tick, TICK_MS);
  onBeforeUnmount(() => clearInterval(timer));
  decide();

  const pose = computed(() =>
    enabled.value
      ? mascotPose({
          tip: tip.value,
          alive: getState().alive,
          idleSeconds: (now.value - lastActivity) / 1000,
          happy: now.value < happyUntil.value,
          sleepSeconds: config.sleepSeconds,
        })
      : 'idle',
  );

  // Loss: only when the player switches maps, with the final profit of the map that just ended.
  function detectLoss(before) {
    const state = getState();
    if (!before || before[6] !== state.session_info?.id) {
      pendingResult = null; // session changed: the previous result no longer speaks
      return;
    }
    const previous = before[2];
    const current = state.current?.started_at;
    if (!previous || !current || previous === current) return;
    const finished = (state.runs || []).find((run) => run.started_at === previous);
    if (finished && finished.profit_divine < 0) pendingResult = { key: previous, outcome: 'loss' };
  }

  // Jackpot at the loot reveal (loss comes from detectLoss).
  function reportMapResult(key, outcome) {
    if (!enabled.value) return;
    lastActivity = clock();
    if (outcome === 'jackpot') {
      happyUntil.value = clock() + config.happyMs;
      celebrated.add(key);
    }
    pendingResult = { key, outcome };
    decide();
  }
  // "Mute Breu for this session" (bubble): applies until the session changes.
  function silence() {
    settings.value.mascotSilencedSession = getState().session_info?.id ?? null;
    tip.value = null;
  }
  function close() {
    if (tip.value) memory = markRead(memory, tip.value.kind);
    tip.value = null;
  }
  // Mouse over bubble (MascotTip, `@hold`): the line waits; when the mouse leaves, it stays for a little longer.
  function hold(on) {
    held = Boolean(on);
    if (!held && tip.value?.text) tip.value = { ...tip.value, expiresAt: Math.max(tip.value.expiresAt, clock() + config.holdGraceMs) };
  }
  function mute(kind) {
    settings.value.mascotMuted = { ...settings.value.mascotMuted, [kind]: true };
    // The loot baseline has its own preference already (the dashboard shows the same tip).
    if (kind === 'loot-base') settings.value.lootTipDismissed = true;
    tip.value = null;
  }

  return { tip, cue, pose, close, mute, silence, hold, reportMapResult, decide };
}
