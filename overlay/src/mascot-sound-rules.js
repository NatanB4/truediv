// Regras dos sons do Breu, puras: testes em tools/mascot_sound_test.mjs.
// O tocador fica em mascot-sound.js.

// Grupos de variações (um arquivo sorteado por vez, sem repetir o último do grupo).
export const SOUND_GROUPS = {
  meow: ['meow-1', 'meow-2', 'meow-3'],
  mrrp: ['mrrp-1', 'mrrp-2'],
  alert: ['meow-alert-1', 'meow-alert-2'],
  sad: ['meow-sad-1', 'meow-sad-2'],
  happy: ['meow-happy-1', 'meow-happy-2', 'meow-happy-3'],
  tip: ['tip'],
};
// Som de cada fala (várias entradas e falas caladas são mudas).
const TIP_SOUNDS = {
  'loot-base': 'tip',
  'inventory-unread': 'alert',
  'stale-baseline': 'alert',
  'inventory-full': 'alert',
  jackpot: 'happy',
  loss: 'sad',
  'new-session': 'mrrp',
};
// Vozes (miados) ainda em escolha pelo usuário: ficam mudas até as gravações finais chegarem.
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
 * Pode tocar o grupo agora?
 * @param ctx     { enabled (Sons do Breu), mascot (Breu à vista), location, windowHidden, dashboard, now }
 * @param lastAt  { grupo: ms } da última vez de cada grupo.
 */
export function canPlay(group, ctx, lastAt = {}) {
  const { enabled = true, mascot = true, location = 'hideout', windowHidden = false, dashboard = false, now = Date.now() } = ctx;
  if (!group || !SOUND_GROUPS[group] || !enabled || !mascot) return false;
  if (VOICE_GROUPS.has(group) && !VOICE_READY) return false;
  // Nunca durante o mapa (só no Hideout ou na revelação).
  if (location === 'map') return false;
  // A dashboard escondida não toca; o overlay toca, porque fica sobre o jogo.
  if (dashboard && windowHidden) return false;
  return lastAt[group] == null || now - lastAt[group] >= SAME_GROUP_GAP_MS;
}
