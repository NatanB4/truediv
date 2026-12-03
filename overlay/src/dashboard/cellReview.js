import { createPending } from './clickGuard.js';

export const CELL_REPLY = Symbol('cell review reply');

export function waystoneLevels(catalog) {
  const levels = new Map();
  for (const item of catalog) {
    const tier = /^Waystone \(Tier (\d+)\)$/.exec(item.name);
    if (!tier || item.stackable !== false) continue;
    const level = Number(tier[1]);
    const previous = levels.get(level);
    if (!previous || (previous.value_divine == null && item.value_divine != null)) {
      levels.set(level, { ...item, level });
    }
  }
  return [...levels.values()].sort((a, b) => a.level - b.level);
}

export function createCellReview({ send, onTimeout, timers, makeId = () => globalThis.crypto.randomUUID() }) {
  let current = null;
  const pending = createPending({
    timers,
    onTimeout: () => {
      current = null;
      onTimeout();
    },
  });
  function close() {
    current = null;
    pending.done();
  }
  return {
    submit(command, payload) {
      if (!pending.start()) return false;
      current = makeId();
      send(command, { ...payload, cell_request_id: current });
      return true;
    },
    answer(message) {
      if (!current || message?.cell_request_id !== current) return false;
      close();
      return true;
    },
    close,
  };
}
