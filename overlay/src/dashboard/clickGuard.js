// Trava curta de cliques depois de uma ação que muda a tela embaixo do cursor (ex.: a linha excluída some
// e a de baixo sobe). Pura e com relógio injetável: testada em tools/dashboard_interactions_test.mjs.
export const CLICK_GUARD_MS = 450;

export function createClickGuard({ now = () => performance.now(), ms = CLICK_GUARD_MS } = {}) {
  let until = 0;
  return {
    hold: (extra = ms) => (until = Math.max(until, now() + extra)),
    blocked: () => now() < until,
  };
}

// Trava até a resposta: `start()` devolve false se já há um pedido em andamento; `done()` libera. Com prazo
// (`timeoutMs`), libera sozinha e chama `onTimeout` (motor sem resposta).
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
