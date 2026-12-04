// What each click in the session prompt does (SessionPrompt.vue). Decisions are pure (engineTexts.js, sessionPromptView);
// locks live here: one click per answer, and no in-flight click or Esc answers an engine that just came back.
import { computed, ref, watch } from 'vue';
import { sessionPromptView } from '../engineTexts.js';
import { createClickGuard, createPending } from './clickGuard.js';

// `engine` and `restarting`: functions reading the current state. `emit`: 'answer' | 'dismiss'.
export function useSessionPrompt({ engine, restarting, emit, guard = createClickGuard(), timers = globalThis }) {
  const remember = ref(false);
  // M8 (UI abuse QA): unlock when the engine closes the prompt (the dialog disappears), or after 8 s with no response so it can be retried.
  const waiting = ref(false);
  const pending = createPending({ timeoutMs: 8000, onTimeout: () => (waiting.value = false), timers });
  const view = computed(() => sessionPromptView(engine(), { waiting: waiting.value, restarting: restarting() }));

  // The prompt (re)opens under the cursor: the second click on the prior "Not now" would land on this dialog's "Continue".
  guard.hold();

  function release() {
    pending.done();
    waiting.value = false;
  }
  // The button changes function in the same position: a click already on its way does not apply to the new function. A reply the previous engine
  // never received does not lock the next one either.
  watch(
    () => view.value.proceed.action,
    () => {
      guard.hold();
      release();
    },
    { flush: 'sync' },
  );

  function answer(choice) {
    if (!engine().ready || guard.blocked() || !pending.start()) return;
    waiting.value = true;
    emit('answer', choice, remember.value);
  }
  function proceed() {
    if (view.value.proceed.action === 'continue') answer('continue');
    else if (!guard.blocked()) emit('dismiss');
  }
  return { remember, view, proceed, startNew: () => answer('new'), release };
}
