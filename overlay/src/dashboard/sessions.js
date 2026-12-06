import { t } from '../i18n/index.js';
import { date } from '../format.js';
// Player sessions on the dashboard (distinct from cost strategies/profiles).
// The view shows the selected session: active by default, another session, or all ('all').
import { computed, ref, watch } from 'vue';
import { activeLeagueId, CURRENT, UNKNOWN } from '../league.js';

export const ALL_SESSIONS = 'all';

export function useSessions(api, live) {
  const list = ref([]);
  // 'active' follows the engine's active session; number = chosen session; 'all' = all sessions.
  const choice = ref('active');
  const activeId = computed(() => live.session_info?.id ?? null);
  const scope = computed(() => (choice.value === 'active' ? activeId.value : choice.value));
  const isActive = computed(() => scope.value !== null && scope.value === activeId.value);
  // Stats for another session (or all sessions) arrive via the `stats` command; active-session stats come in state.
  const otherStats = ref(null);
  let retryStats = false;
  // Stats league (W7): 'current' = league in use; a name = another league with maps; 'unknown' = maps
  // without a recorded league. This is a UI filter and does not change the league in use. Medians never combine leagues.
  const league = ref(CURRENT);
  // Name sent with the request: resolve the league in use here so the response can be checked.
  const activeLeague = computed(() => activeLeagueId(live.league));
  const leagueAsked = computed(() => {
    if (league.value !== CURRENT) return league.value;
    return live.league ? (activeLeague.value ?? UNKNOWN) : null; // null: engine predating W7
  });
  const fromState = computed(() => isActive.value && league.value === CURRENT);

  const refresh = () => api.command('sessions');
  function requestStats() {
    retryStats = false;
    if (fromState.value || scope.value === null) return;
    otherStats.value = null;
    api.command('stats', { session: scope.value, ...(leagueAsked.value ? { league: leagueAsked.value } : {}) });
  }
  const shown = computed(() => {
    if (fromState.value) return live.stats ?? null;
    const found = otherStats.value;
    const sameLeague = !leagueAsked.value || found?.league === undefined || found?.league === leagueAsked.value;
    return found?.session === scope.value && sameLeague ? found : null;
  });
  const periods = computed(() => shown.value?.periods ?? null);
  // Leagues with maps in the current view ([{ league, runs }]) and the one shown in stats.
  const leagues = computed(() => shown.value?.leagues ?? []);
  const shownLeague = computed(() => shown.value?.league ?? leagueAsked.value);
  // If the selected session was deleted, return to the active one.
  watch(list, (sessions) => {
    if (typeof choice.value === 'number' && !sessions.some((s) => s.id === choice.value)) choice.value = 'active';
  });
  watch(scope, () => {
    league.value = CURRENT; // another session: return to the league in use (its other leagues are a click away)
    requestStats();
  });
  watch(league, requestStats);
  watch(() => (live.current?.active === true ? `${live.current.started_at}|${live.current.seed}` : null), requestStats);
  // The league in use changed: show its stats.
  watch(activeLeague, () => {
    league.value = CURRENT;
    requestStats();
  });
  watch(activeId, refresh);

  const others = computed(() => list.value.filter((s) => s.id !== activeId.value));
  // Deletion: the engine first counts what is removed with the session (return captures and crops from the session's maps),
  // because these images also serve as real data for the reader. Confirmation appears in the session
  // row itself (SessionsPanel), with counts.
  const forgetPreview = ref(null);
  function remove(session) {
    forgetPreview.value = { id: session.id, name: session.name, maps: session.maps, captures: null, crops: null };
    api.command('session_forget_preview', { id: session.id });
  }
  // F10: the engine deletes only with `confirm: true`, the marker (`mark`), and the protection shown in the confirmation; if anything
  // changed in the meantime (e.g. a new map entered the session), it sends a new preview and the confirmation reopens.
  // Engine error while deletion is pending: the row stuck on "Deleting…" responds again.
  const deleteError = ref(0);
  let deletingId = null;
  function confirmRemove(id) {
    deletingId = id;
    const shown = forgetPreview.value?.id === id ? forgetPreview.value : null;
    forgetPreview.value = null;
    api.command('session_delete', { id, confirm: true, protected: shown?.protected === true, mark: shown?.mark ?? '' });
  }
  const cancelRemove = () => (forgetPreview.value = null);

  function onMessage(message) {
    // A complete state confirms the database is readable again after a scoped query failed.
    if (message.type === 'error' && message.cmd === 'stats' && message.code === 'engine.command.db_busy') retryStats = true;
    if (message.type === 'state' && message.db_busy === false && retryStats) requestStats();
    if (message.type === 'error' && deletingId !== null) {
      deletingId = null;
      deleteError.value += 1;
      return false; // the error proceeds to the footer
    }
    if (message.type === 'session_forget_preview') {
      if (forgetPreview.value?.id === message.id) forgetPreview.value = { ...forgetPreview.value, ...message };
      else if (message.again) {
        const session = list.value.find((s) => s.id === message.id);
        if (session) forgetPreview.value = { id: session.id, name: session.name, maps: session.maps, ...message };
      }
    } else if (message.type === 'sessions') {
      list.value = message.sessions;
      if (deletingId !== null && !message.sessions.some((s) => s.id === deletingId)) deletingId = null;
    } else if (message.type === 'stats') {
      otherStats.value = message;
      if (shown.value === otherStats.value) retryStats = false;
    } else return false;
    return true;
  }
  return {
    list,
    others,
    choice,
    scope,
    isActive,
    periods,
    league,
    leagueAsked,
    leagues,
    shownLeague,
    refresh,
    requestStats,
    remove,
    forgetPreview,
    confirmRemove,
    deleteError,
    cancelRemove,
    onMessage,
  };
}

const dateTime = (iso) => (iso ? date(iso, { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '');
export const sessionDates = (session) => `${dateTime(session.started_at)} – ${session.ended_at ? dateTime(session.ended_at) : t('common.now')}`;

export function sessionName(session) {
  if (session.name_kind === 'previous') return t('dashboard.sessionsPanel.earlierSession');
  if (session.name_kind === 'date') return dateTime(session.started_at);
  return session.name;
}
