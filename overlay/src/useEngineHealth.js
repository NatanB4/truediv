// Connect engine state (L16) to a screen: latest engine_status from the main process, time of the
// latest state, and a 1 s clock to notice when the engine goes quiet without warning. Message handling
// is pure (engineMessageStep in engineHealth.js), tested in tools/engine_recovery_test.mjs and engine_order_test.mjs.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { ENGINE_UNKNOWN, engineMessageStep, engineProblem, restartLeft } from './engineHealth.js';

export function useEngineHealth(live, { onRecovered = () => {} } = {}) {
  const status = ref(ENGINE_UNKNOWN);
  const lastStateAt = ref(0);
  const silent = ref(false);
  const restoreInterrupted = ref(false);
  const now = ref(Date.now());
  let timer = null;

  // Call for every engine message (before any `return` in the screen's handler).
  function onMessage(message) {
    if (message.type === 'engine_silent') silent.value = message.silent === true;
    if (message.type === 'restore_interrupted') restoreInterrupted.value = true;
    if (message.type !== 'engine_status' && message.type !== 'state' && message.type !== 'db_wait') return;
    const { next, recovered } = engineMessageStep(status.value, message, Date.now());
    status.value = next;
    now.value = Date.now();
    if (message.type === 'state') lastStateAt.value = now.value;
    if (recovered) onRecovered(); // new engine: screens re-request what they only requested on open
  }

  onMounted(() => (timer = setInterval(() => (now.value = Date.now()), 1000)));
  onBeforeUnmount(() => clearInterval(timer));

  const problem = computed(() =>
    engineProblem(
      {
        alive: live.alive,
        health: live.health,
        engineStatus: status.value.status,
        engineReason: status.value.reason,
        engineDetail: status.value.detail,
        dbWait: status.value.dbWait,
        dbBusy: status.value.ready && live.db_busy === true,
        silent: silent.value,
        lastStateAt: lastStateAt.value,
        restartPending: status.value.restartPending && !silent.value,
      },
      now.value,
    ),
  );
  // M2 (UI abuse QA): the supervisor gave up, so the screen offers "Try again" (never for a database that will not open).
  const gaveUp = computed(() => status.value.gaveUp);
  const restartAvailable = computed(() => silent.value && problem.value?.kind === 'stale');
  // Actual countdown to the next attempt (seconds; null if none is scheduled).
  const restartIn = computed(() => restartLeft(status.value.restartAt, now.value));
  const dismissRestoreInterrupted = () => (restoreInterrupted.value = false);
  return { status, problem, onMessage, gaveUp, restartIn, restartAvailable, restoreInterrupted, dismissRestoreInterrupted };
}
