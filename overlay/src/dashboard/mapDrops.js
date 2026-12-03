// O que cada mapa dá (F6): pede ao motor a tabela da sessão e do período e guarda a resposta.
// Mesmo padrão de sessions.js: o Dashboard repassa as mensagens por `onMessage`.
import { computed, ref } from 'vue';
import { outsideTexts } from './mapDropsOutside.js';

export const COMMAND = 'map_drops';
// Igual a MIN_APPEARANCES do motor (truediv/map_drops.py).
export const MIN_APPEARANCES = 3;

export function useMapDrops(api) {
  const data = ref(null);
  const wanted = ref(null);
  // A tabela e os textos dos mapas de fora dela saem da mesma resposta, e só da que foi pedida por último.
  const answer = computed(() => (data.value && data.value.key === wanted.value ? data.value : null));
  const maps = computed(() => answer.value?.maps ?? null);
  const outside = computed(() => (maps.value ? outsideTexts(answer.value) : null));
  const unreadable = computed(() => answer.value?.outside?.unreadable ?? 0);
  const unreadableScope = computed(() => {
    if (!answer.value) return null;
    const { session, range, league } = answer.value;
    return { session, range, league };
  });

  // `keep`: atualização do mesmo pedido (um mapa fechou); a tabela atual fica até a resposta.
  // `league`: a liga dos mapas (W7); sem ela, a tabela é a da liga em uso. Drops de ligas diferentes não se somam.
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
