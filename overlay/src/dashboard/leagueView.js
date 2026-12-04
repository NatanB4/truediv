// League in use on the dashboard (W7): open selector, player selection or confirmation, and note on the
// map list that combines leagues. Text and rules live in ../league.js.
import { computed, ref } from 'vue';
import { mixKind, mixedNote } from '../league.js';

export function useLeagueView(api, live, sessions, runs) {
  // The header chip opens the selector and the banner asks for confirmation.
  const show = ref(false);
  function choose(choice) {
    show.value = false;
    api.command('league_set', choice);
  }
  // Banner "Confirm": immediate unless the session contains earlier maps (the selector asks whether it applies to them).
  function confirm() {
    if (live.league?.unconfirmed_maps) show.value = true;
    else api.command('league_set', { league: live.league.id });
  }
  // Map list from multiple leagues (e.g. "All sessions"): the total combines different economies.
  // In the active session, the league banner already says this.
  const sessionMixed = computed(() => mixKind((live.league?.session || []).map((row) => row.league)) === 'mixed');
  const note = computed(() => (sessions.isActive.value && sessionMixed.value ? null : mixedNote(runs.value)));
  return { show, choose, confirm, note };
}
