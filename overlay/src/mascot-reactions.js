// Breu's reactions to overlay events without speech. These are small gestures
// (type `react` in frames.json), only in Hideout, never with a bubble or reveal on screen, one at a time
// and without a queue. Memory is a plain object the caller keeps and passes back.

// Dirty baseline: item on cursor, moving, or under the tooltip. Nothing has been lost yet.
const BASE_DIRTY = new Set(['mouse_over_items', 'unread_items', 'blank_cells']);
// Priority, from most to least important.
export const REACTIONS = ['concern', 'puzzled', 'downcast', 'pleased', 'watch'];
// Between two reactions. An unread return (`concern`) bypasses the wait; watching the read (`watch`) does not count.
export const REACTION_GAP_MS = 20_000;

export function emptyReactionMemory() {
  return { seen: {}, lastAt: null, primed: false };
}

/**
 * Reactions that fit now, each with a stable key (the same key reacts only once):
 * - concern  pending capture: the map return was not read (failed or waiting);
 * - puzzled  incomplete baseline: the baseline read was dirty;
 * - downcast bad run: map closed at a loss without the consolation line (`lossKey`);
 * - pleased  good loot: the current map made a profit (once per map);
 * - watch    the engine is reading the return.
 */
export function reactionCandidates(state, { lossKey = null } = {}) {
  if (!state?.alive) return [];
  const list = [];
  const capture = state.capture || {};
  const run = state.current?.active ? state.current : null;
  const runKey = run ? (run.started_at ?? run.number) : 'none';
  const mark = capture.at || capture.base_at || '';
  const returnMissing = capture.phase === 'failed' || (capture.phase === 'pending' && capture.return_pending === true);
  if (returnMissing) list.push({ gesture: 'concern', key: `concern:${runKey}:${capture.phase}:${capture.reason || ''}:${mark}` });
  else if (capture.phase === 'pending' && BASE_DIRTY.has(capture.reason)) list.push({ gesture: 'puzzled', key: `puzzled:${runKey}:${capture.reason}:${mark}` });
  if (lossKey != null) list.push({ gesture: 'downcast', key: `downcast:${lossKey}` });
  if (run && capture.phase === 'done' && Number(run.profit_divine) > 0) list.push({ gesture: 'pleased', key: `pleased:${runKey}` });
  if (capture.phase === 'reading') list.push({ gesture: 'watch', key: `watch:${runKey}:${run?.entries ?? 0}` });
  return list.sort((a, b) => REACTIONS.indexOf(a.gesture) - REACTIONS.indexOf(b.gesture));
}

/**
 * Decide the current reaction.
 * @param options now (ms), enabled (mascot on and unmuted), busy (reveal on screen or
 *                guide or overlay hidden), talking (bubble or warning pose), lossKey (map at a loss
 *                without a speech line), and celebrated (jackpot maps that already celebrated).
 * @returns { reaction: { gesture, key } | null, memory }
 */
export function nextReaction(state, memory = emptyReactionMemory(), options = {}) {
  const { now = Date.now(), enabled = true, busy = false, talking = false, lossKey = null, celebrated = [] } = options;
  const next = { ...memory, seen: { ...memory.seen } };
  // The jackpot already celebrated: no "good loot" reaction on top.
  for (const key of celebrated) next.seen[`pleased:${key}`] = true;
  const found = reactionCandidates(state, { lossKey }).filter((item) => !next.seen[item.key]);
  const drop = (items) => items.forEach((item) => (next.seen[item.key] = true));

  // First state: what was already true when the app opened is not new.
  if (!next.primed && state?.alive) {
    next.primed = true;
    drop(found);
    return { reaction: null, memory: next };
  }
  if (!found.length) return { reaction: null, memory: next };
  if (!enabled) {
    drop(found);
    return { reaction: null, memory: next };
  }
  // Watching the read only applies immediately; the rest wait for a free Hideout (no bubble or reveal).
  const waiting = state.location !== 'hideout' || busy || talking;
  if (waiting) {
    drop(found.filter((item) => item.gesture === 'watch'));
    return { reaction: null, memory: next };
  }
  const gapOpen = next.lastAt == null || now - next.lastAt >= REACTION_GAP_MS;
  const pick = found.find((item) => gapOpen || item.gesture === 'concern' || item.gesture === 'watch');
  // One at a time, no queue: discard anything that cannot play now.
  drop(found);
  if (!pick) return { reaction: null, memory: next };
  if (pick.gesture !== 'watch') next.lastAt = now;
  return { reaction: pick, memory: next };
}
