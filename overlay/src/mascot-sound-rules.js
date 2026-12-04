// Pure rules for Breu's sounds: tests in tools/mascot_sound_test.mjs.
// The player is in mascot-sound.js.

// Variation groups (draw one file at a time without repeating the group's last file).
export const SOUND_GROUPS = {
  meow: ['meow-1', 'meow-2', 'meow-3'],
  mrrp: ['mrrp-1', 'mrrp-2'],
  alert: ['meow-alert-1', 'meow-alert-2'],
  sad: ['meow-sad-1', 'meow-sad-2'],
  happy: ['meow-happy-1', 'meow-happy-2', 'meow-happy-3'],
  tip: ['tip'],
};
// Sound for each line (multiple entries and quiet lines are silent).
const TIP_SOUNDS = {
  'loot-base': 'tip',
  'inventory-unread': 'alert',
  'stale-baseline': 'alert',
  'inventory-full': 'alert',
  jackpot: 'happy',
  loss: 'sad',
  'new-session': 'mrrp',
};
// The user is still selecting voices (meows): they stay silent until the final recordings arrive.
export const VOICE_GROUPS = new Set(['meow', 'mrrp', 'alert', 'sad', 'happy']);
export const VOICE_READY = false;
export const SAME_GROUP_GAP_MS = 10_000;

export function soundForTip(tip) {
  return tip && !tip.silent && tip.text ? TIP_SOUNDS[tip.kind] || null : null;
}

export function pickVariant(group, last, random = Math.random) {
  const files = SOUND_GROUPS[group] || [];
  const pool = files.length > 1 ? files.filter((file) => file !== last) : files;
  return pool[Math.min(pool.length - 1, Math.floor(random() * pool.length))] || null;
}

/**
 * Can this group play now?
 * @param ctx     { enabled (Breu sounds), mascot (Breu visible), location, windowHidden, dashboard, now }
 * @param lastAt  { group: ms } for the last playback of each group.
 */
export function canPlay(group, ctx, lastAt = {}) {
  const { enabled = true, mascot = true, location = 'hideout', windowHidden = false, dashboard = false, now = Date.now() } = ctx;
  if (!group || !SOUND_GROUPS[group] || !enabled || !mascot) return false;
  if (VOICE_GROUPS.has(group) && !VOICE_READY) return false;
  // Never during a map (only in Hideout or during the reveal).
  if (location === 'map') return false;
  // A hidden dashboard does not play sounds; the overlay does because it stays over the game.
  if (dashboard && windowHidden) return false;
  return lastAt[group] == null || now - lastAt[group] >= SAME_GROUP_GAP_MS;
}
