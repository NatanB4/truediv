// Brief click lock after an action changes the screen under the cursor (e.g. a deleted row disappears
// and the row below moves up). Pure, with an injectable clock: tested in tools/dashboard_interactions_test.mjs.
export const CLICK_GUARD_MS = 450;

export function createClickGuard({ now = () => performance.now(), ms = CLICK_GUARD_MS } = {}) {
  let until = 0;
  return {
    hold: (extra = ms) => (until = Math.max(until, now() + extra)),
    blocked: () => now() < until,
  };
}

// Locked until the response: `start()` returns false if a request is already in progress; `done()` unlocks. With a timeout
// (`timeoutMs`), it unlocks itself and calls `onTimeout` (the engine did not answer).
export function createPending({ timeoutMs = 10000, onTimeout = () => {}, timers = globalThis } = {}) {
  let timer = null;
  let busy = false;
  return {
    start() {
      if (busy) return false;
      busy = true;
      timer = timers.setTimeout(() => {
        busy = false;
        onTimeout();
      }, timeoutMs);
      return true;
    },
    done() {
      timers.clearTimeout(timer);
      busy = false;
    },
    busy: () => busy,
  };
}
