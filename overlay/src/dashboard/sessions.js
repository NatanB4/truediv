import { t } from '../i18n/index.js';
import { date } from '../format.js';
// Sessões do jogador na dashboard (não confundir com estratégias/perfis de custo).
// A vista mostra a sessão escolhida: por padrão a ativa, ou outra, ou todas ('all').
import { computed, ref, watch } from 'vue';
import { CURRENT, UNKNOWN } from '../league.js';

export const ALL_SESSIONS = 'all';

export function useSessions(api, live) {
  const list = ref([]);
  // 'active' segue a sessão ativa do motor; número = sessão escolhida; 'all' = todas.
  const choice = ref('active');
  const activeId = computed(() => live.session_info?.id ?? null);
  const scope = computed(() => (choice.value === 'active' ? activeId.value : choice.value));
  const isActive = computed(() => scope.value !== null && scope.value === activeId.value);
  // Estatísticas de outra sessão (ou de todas) chegam pelo comando `stats`; as da ativa vêm no estado.
  const otherStats = ref(null);
  // Liga das estatísticas (W7): 'current' = a liga em uso; um nome = outra liga com mapas; 'unknown' = mapas
  // sem liga registrada. É um filtro da tela, não muda a liga em uso. Medianas nunca juntam ligas.
  const league = ref(CURRENT);
  // Nome que vai no pedido: a liga em uso é resolvida aqui, para a resposta poder ser conferida.
  const leagueAsked = computed(() => {
    if (league.value !== CURRENT) return league.value;
    return live.league ? (live.league.id ?? UNKNOWN) : null; // null: motor anterior à W7
  });
  const fromState = computed(() => isActive.value && league.value === CURRENT);

  const refresh = () => api.command('sessions');
  function requestStats() {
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
  // Ligas com mapas no que está à vista ([{ league, runs }]) e a que as estatísticas mostram.
  const leagues = computed(() => shown.value?.leagues ?? []);
  const shownLeague = computed(() => shown.value?.league ?? leagueAsked.value);
  // Sessão escolhida que foi excluída: volta para a ativa.
  watch(list, (sessions) => {
    if (typeof choice.value === 'number' && !sessions.some((s) => s.id === choice.value)) choice.value = 'active';
  });
  watch(scope, () => {
    league.value = CURRENT; // outra sessão: volta para a liga em uso (as outras ligas dela ficam a um clique)
    requestStats();
  });
  watch(league, requestStats);
  // A liga em uso trocou: as estatísticas à vista passam a ser as dela.
  watch(
    () => live.league?.id,
    () => {
      league.value = CURRENT;
      requestStats();
    },
  );
  watch(activeId, refresh);

  const others = computed(() => list.value.filter((s) => s.id !== activeId.value));
  // Excluir: o motor conta antes o que sai junto (capturas da volta e recortes dos mapas da sessão),
  // porque essas imagens também servem de dado real para o leitor. A confirmação é na própria
  // linha da sessão (SessionsPanel), com as contagens.
  const forgetPreview = ref(null);
  function remove(session) {
    forgetPreview.value = { id: session.id, name: session.name, maps: session.maps, captures: null, crops: null };
    api.command('session_forget_preview', { id: session.id });
  }
  // F10: o motor só apaga com `confirm: true`, a marca (`mark`) e a proteção que a confirmação mostrou; se algo
  // mudou no meio (ex.: um mapa novo entrou na sessão), ele devolve a prévia nova e a confirmação reabre.
  // Erro do motor com uma exclusão pendente: a linha travada em "Excluindo…" volta a responder.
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
    if (message.type === 'error' && deletingId !== null) {
      deletingId = null;
      deleteError.value += 1;
      return false; // o erro segue para o rodapé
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
    } else if (message.type === 'stats') otherStats.value = message;
    else return false;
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
