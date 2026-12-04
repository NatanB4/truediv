// Logic for Breu's (the mascot's) speech, without access to the UI or DOM
// (tests in tools/mascot_test.mjs).
//
// Receives the same engine state the overlay already shows (`state` message) and, at the end
// of each map, the reveal result. Determines the current line; memory is a
// plain object the caller keeps and passes back on the next call.
import { t } from './i18n/index.js';
import { TIP_LINE_KEYS, TIP_POSES } from './mascot-texts.js';
import { inventoryAlmostFull } from './capture.js';

export const MASCOT_POSES = ['idle', 'tip', 'alert', 'sleep', 'happy'];
// Priority: unread inventory > old baseline > jackpot > loss > others.
export const TIP_KINDS = ['inventory-unread', 'stale-baseline', 'jackpot', 'inventory-full', 'loss', 'new-session', 'multi-entry', 'loot-base'];
export const ALERT_KINDS = new Set(['inventory-unread', 'stale-baseline', 'inventory-full']);
// Warnings the overlay also shows as text (capture indicator, old-baseline banner): when
// the interval between lines suppresses the bubble, they still appear as a pose, and the text explains.
const TEXT_BACKED = new Set(['inventory-unread', 'stale-baseline']);
// In minimal mode the overlay is for mapping: warnings and new session only (the reveal already celebrates jackpots).
const MINIMAL_KINDS = new Set([...ALERT_KINDS, 'new-session']);

// Anti-spam numbers (configurable via `options.config`).
export const DEFAULT_CONFIG = {
  minGapMs: 600_000, // no more than 1 unsolicited line every 10 min; jackpot (1 per map) is the exception
  afterSpeechMs: 60_000, // breathing room after any bubble (including jackpot): a tip cannot follow a line immediately
  tipTtlMs: 5_000, // a bubble disappears on its own; long lines get more reading time (below)
  tipCharMs: 50, // + 50 ms per character over 30 (60 characters: 6.5 s)
  tipMaxMs: 8_000,
  holdGraceMs: 1_500, // after the mouse leaves the bubble, the line remains for this long
  holdMaxMs: 20_000, // hovering holds the bubble for at most 20 s, and never in a map
  sleepSeconds: 300, // with nothing new, sleep
  happyMs: 4_000, // `happy` returns to `idle`
  ignoreLimit: 2, // warning ignored twice in a row: mute until the session ends
  lossEvery: 3, // loss: at most 1 line per 3 maps ending at a loss
  freeCellsLimit: 6, // nearly full inventory: at most 6 free cells (configurable)
  // Per-session cap on recurring lines: after this, the trigger stays silent until the next session.
  sessionCap: { 'multi-entry': 2, 'inventory-full': 3, loss: 3 },
};

// Bubble duration: minimum plus a little per character to allow time to read long lines.
export function tipDuration(text, config = DEFAULT_CONFIG) {
  return Math.min(config.tipMaxMs, config.tipTtlMs + Math.max(0, String(text || '').length - 30) * config.tipCharMs);
}

export function emptyMemory() {
  return {
    seen: {},
    posed: {},
    lastAt: null, // most recent line that counts toward the 10 min interval
    lastSpokeAt: null, // most recent bubble of any type (breathing room)
    lastLine: {},
    ignored: {},
    count: {},
    lossSeq: 0,
    resultKey: null,
    sessionId: null,
    primed: false,
  };
}

function copy(memory) {
  return {
    ...memory,
    seen: { ...memory.seen },
    posed: { ...memory.posed },
    lastLine: { ...memory.lastLine },
    ignored: { ...memory.ignored },
    count: { ...memory.count },
  };
}

// Triggers present now, each with a stable key (the same key speaks only once).
export function candidates(
  state,
  { lootTipDismissed = false, mapResult = null, lossSeq = 0, lossEvery = DEFAULT_CONFIG.lossEvery, freeCellsLimit = DEFAULT_CONFIG.freeCellsLimit } = {},
) {
  if (!state?.alive) return [];
  const list = [];
  const run = state.current;
  if (run?.active) {
    const runKey = run.started_at ?? run.number;
    if (run.incomplete) list.push({ kind: 'inventory-unread', key: `inventory-unread:${runKey}` });
    if (run.stale_entries?.length) list.push({ kind: 'stale-baseline', key: `stale-baseline:${runKey}` });
    // Only on the second entry; silent from the third onward.
    if (run.entries === 2) list.push({ kind: 'multi-entry', key: `multi-entry:${runKey}` });
  }
  if (mapResult?.outcome === 'jackpot') list.push({ kind: 'jackpot', key: `jackpot:${mapResult.key}` });
  // Nearly full inventory: in Hideout, before a map, based on the latest read (once per read).
  if (inventoryAlmostFull(state, freeCellsLimit)) {
    list.push({ kind: 'inventory-full', key: `inventory-full:${state.free_cells_at}` });
  }
  if (mapResult?.outcome === 'loss' && (lossSeq - 1) % lossEvery === 0) list.push({ kind: 'loss', key: `loss:${mapResult.key}` });
  const session = state.session_info;
  if (session?.id != null && !state.runs?.length) list.push({ kind: 'new-session', key: `session:${session.id}` });
  // Loot baseline: at the first inventory read of the session (engine `baseline_read_at`).
  // Engine without the field: use the old rule (before the first map, in Hideout, tip not dismissed).
  if ('baseline_read_at' in state) {
    const ready = !('capture' in state) || (state.location === 'hideout' && state.capture?.phase === 'base');
    if (ready && state.baseline_read_at && !state.runs?.length) list.push({ kind: 'loot-base', key: `loot-base:${session?.id}` });
  } else if (!lootTipDismissed && !state.runs?.length && state.location === 'hideout') {
    list.push({ kind: 'loot-base', key: 'loot-base' });
  }
  return list.sort((a, b) => TIP_KINDS.indexOf(a.kind) - TIP_KINDS.indexOf(b.kind));
}

// Draw a variant without repeating the last one used for that trigger.
function pickLineKey(kind, last, random) {
  const lines = TIP_LINE_KEYS[kind];
  const pool = lines.length > 1 ? lines.filter((line) => line !== last) : lines;
  return pool[Math.min(pool.length - 1, Math.floor(random() * pool.length))];
}

/**
 * Determine the current line.
 * @param state   engine `state` message (with `alive`).
 * @param memory  memory returned by the previous call (or emptyMemory()).
 * @param options now (ms), config (partial DEFAULT_CONFIG), enabled (mascot on),
 *                muted ({ kind: true }), mode ('extended' | 'compact' | 'minimal'),
 *                busy (loot reveal on screen: defer), lootTipDismissed,
 *                mapResult ({ key, outcome: 'jackpot' | 'loss' | 'normal' }, at map end),
 *                and random (() => [0, 1)).
 * @returns { tip, memory }. tip = { kind, key, level, pose, text, silent, shownAt, expiresAt }
 *          or null. `silent`: warning muted by the user; just the `alert` pose, no bubble.
 */
export function nextTip(state, memory = emptyMemory(), options = {}) {
  const { now = Date.now(), enabled = true, muted = {}, mode = 'extended', busy = false, lootTipDismissed = false, random = Math.random } = options;
  let { mapResult = null } = options;
  const config = { ...DEFAULT_CONFIG, ...options.config };
  const next = copy(memory);

  // Session changed: muted warnings can speak again and the loss count resets.
  const sessionId = state?.session_info?.id ?? null;
  if (sessionId !== next.sessionId) {
    if (next.sessionId !== null) {
      Object.assign(next, { ignored: {}, count: {}, lossSeq: 0 });
      // A map result from the previous session does not speak in the new session.
      if (mapResult) next.resultKey = mapResult.key;
      mapResult = null;
    }
    next.sessionId = sessionId;
  }
  if (mapResult && mapResult.key !== next.resultKey) {
    next.resultKey = mapResult.key;
    if (mapResult.outcome === 'loss') next.lossSeq += 1;
  }
  const found = candidates(state, {
    lootTipDismissed,
    mapResult,
    lossSeq: next.lossSeq,
    lossEvery: config.lossEvery,
    freeCellsLimit: config.freeCellsLimit,
  }).filter((item) => !next.seen[item.key]);

  // First state: the session that was already open is not a "new session".
  if (!next.primed && state?.alive) {
    next.primed = true;
    for (const item of found) if (item.kind === 'new-session') next.seen[item.key] = true;
  }
  // With the reveal on screen, only the jackpot speaks (except in minimal mode, where the two would compete for space);
  // the rest wait until it disappears.
  const fresh = found.filter((item) => !next.seen[item.key] && (!busy || (item.kind === 'jackpot' && mode !== 'minimal')));
  if (!fresh.length) return { tip: null, memory: next };

  // No bubbles in the map: keep the line and show it on return to Hideout if it still applies.
  // A warning can appear as only a pose (no text), once per trigger.
  if (state.location === 'map') {
    const alert = enabled && fresh.find((item) => ALERT_KINDS.has(item.kind) && !muted[item.kind] && !next.posed[item.key]);
    if (!alert) return { tip: null, memory: next };
    next.posed[alert.key] = true;
    return {
      tip: { kind: alert.kind, key: alert.key, level: 'alert', pose: 'alert', text: '', silent: true, shownAt: now, expiresAt: now + config.tipTtlMs },
      memory: next,
    };
  }

  // One line at a time, no queue: discard anything that cannot play now.
  for (const item of fresh) next.seen[item.key] = true;
  if (!enabled) return { tip: null, memory: next };
  const gapOpen = next.lastAt == null || now - next.lastAt >= config.minGapMs;
  // Breathing room: immediately after a bubble (jackpot does not count toward the interval, but takes up screen space), only
  // warnings speak. Discard tips at that time, just as when the interval blocks them.
  const breathing = next.lastSpokeAt != null && now - next.lastSpokeAt < config.afterSpeechMs;
  // Silent line (pose only): a warning ignored twice in a row, an old baseline outside minimal mode (the text
  // banner already warns), or a warning with overlay text blocked by the interval (a recent tip does not
  // silence a warning: it becomes a pose). No bubble opens, so it neither observes nor fills the interval.
  const isSilent = (item) =>
    (ALERT_KINDS.has(item.kind) && (next.ignored[item.kind] || 0) >= config.ignoreLimit) ||
    (item.kind === 'stale-baseline' && mode !== 'minimal') ||
    (TEXT_BACKED.has(item.kind) && !gapOpen);
  // Per-session cap: exclude any trigger that has already spoken enough.
  const capped = (item) => (next.count[item.kind] || 0) >= (config.sessionCap?.[item.kind] ?? Infinity);
  const pick = fresh.find(
    (item) =>
      !muted[item.kind] &&
      !capped(item) &&
      (mode !== 'minimal' || MINIMAL_KINDS.has(item.kind)) &&
      // Only the jackpot bypasses the interval (and only once per map, by key).
      (isSilent(item) || item.kind === 'jackpot' || (gapOpen && !(breathing && !ALERT_KINDS.has(item.kind)))),
  );
  if (!pick) return { tip: null, memory: next };

  const level = ALERT_KINDS.has(pick.kind) ? 'alert' : 'tip';
  const base = { kind: pick.kind, key: pick.key, level, pose: TIP_POSES[pick.kind], shownAt: now, expiresAt: now + config.tipTtlMs };
  if (isSilent(pick)) return { tip: { ...base, text: '', silent: true }, memory: next };
  const lineKey = pickLineKey(pick.kind, next.lastLine[pick.kind], random);
  const text = t(lineKey);
  next.lastLine[pick.kind] = lineKey;
  next.count[pick.kind] = (next.count[pick.kind] || 0) + 1;
  base.expiresAt = now + tipDuration(text, config);
  // Jackpot is the exception: it does not count toward the interval for unsolicited lines.
  if (pick.kind !== 'jackpot') next.lastAt = now;
  next.lastSpokeAt = now;
  return { tip: { ...base, text, silent: false }, memory: next };
}

// If the bubble disappeared by itself (no one clicked), count the warning as ignored.
export function markIgnored(memory, kind) {
  if (!ALERT_KINDS.has(kind)) return memory;
  return { ...memory, ignored: { ...memory.ignored, [kind]: (memory.ignored[kind] || 0) + 1 } };
}

// The user closed the bubble: they read it, so reset the "ignored" streak.
export function markRead(memory, kind) {
  return { ...memory, ignored: { ...memory.ignored, [kind]: 0 } };
}

// Does the open line still apply? Hide it when it expires or when the warning leaves state.
export function tipStillValid(tip, state, now = Date.now()) {
  if (!tip || now >= tip.expiresAt) return false;
  if (!['inventory-unread', 'stale-baseline', 'multi-entry', 'loot-base'].includes(tip.kind)) return true;
  return candidates(state).some((item) => item.key === tip.key);
}

// Pose: open line's pose > happy (jackpot) > sleeping (idle or engine stopped) > still.
export function mascotPose({ tip = null, alive = true, idleSeconds = 0, happy = false, sleepSeconds = DEFAULT_CONFIG.sleepSeconds } = {}) {
  if (tip) return tip.pose;
  if (happy) return 'happy';
  if (!alive || idleSeconds >= sleepSeconds) return 'sleep';
  return 'idle';
}
