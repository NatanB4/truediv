// What each map drops (F6): ask the engine for the session and period table and retain the response.
// Same pattern as sessions.js: Dashboard forwards messages via `onMessage`.
import { computed, ref } from 'vue';
import { outsideTexts } from './mapDropsOutside.js';

export const COMMAND = 'map_drops';
// Same as the engine's MIN_APPEARANCES (truediv/map_drops.py).
export const MIN_APPEARANCES = 3;

export function useMapDrops(api) {
  const data = ref(null);
  const wanted = ref(null);
  // The table and the text about excluded maps come from the same response, and only from the latest request.
  const answer = computed(() => (data.value && data.value.key === wanted.value ? data.value : null));
  const maps = computed(() => answer.value?.maps ?? null);
  const outside = computed(() => (maps.value ? outsideTexts(answer.value) : null));
  const unreadable = computed(() => answer.value?.outside?.unreadable ?? 0);
  const unreadableScope = computed(() => {
    if (!answer.value) return null;
    const { session, range, league } = answer.value;
    return { session, range, league };
  });

  // `keep`: refresh of the same request (a map closed); keep the current table until the response.
  // `league`: the maps' league (W7); if omitted, the table is for the league in use. Drops from different leagues are never combined.
  function request(session, range, { keep = false, league = null } = {}) {
    if (session === null || session === undefined) return;
    if (!keep) data.value = null;
    wanted.value = `${session}|${range}|${league ?? ''}`;
    api.command(COMMAND, { session, range, ...(league ? { league } : {}) });
  }

  function onMessage(message) {
    if (message.type !== COMMAND) return false;
    const { session, range, league, maps: table, outside: left } = message;
    data.value = { key: `${session}|${range}|${league ?? ''}`, session, range, league, maps: table, outside: left };
    return true;
  }
  return { maps, outside, unreadable, unreadableScope, request, onMessage };
}
