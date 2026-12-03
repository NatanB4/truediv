// Liga em uso na dashboard (W7): o seletor aberto, a escolha ou confirmação do jogador e a nota da
// lista de mapas que junta ligas. Os textos e as regras ficam em ../league.js.
import { computed, ref } from 'vue';
import { mixKind, mixedNote } from '../league.js';

export function useLeagueView(api, live, sessions, runs) {
  // O chip do cabeçalho abre o seletor e a faixa pede a confirmação.
  const show = ref(false);
  function choose(choice) {
    show.value = false;
    api.command('league_set', choice);
  }
  // "Confirmar" da faixa: direto, salvo se a sessão tem mapas feitos antes (o seletor pergunta se vale para eles).
  function confirm() {
    if (live.league?.unconfirmed_maps) show.value = true;
    else api.command('league_set', { league: live.league.id });
  }
  // Lista de mapas de mais de uma liga (ex.: "Todas as sessões"): o total soma economias diferentes.
  // Na sessão ativa a faixa da liga já diz isso.
  const sessionMixed = computed(() => mixKind((live.league?.session || []).map((row) => row.league)) === 'mixed');
  const note = computed(() => (sessions.isActive.value && sessionMixed.value ? null : mixedNote(runs.value)));
  return { show, choose, confirm, note };
}
