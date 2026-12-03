<script setup>
import { computed } from 'vue';
import { quoteTime } from '../format.js';

const props = defineProps({ live: { type: Object, required: true } });

const notices = computed(() => {
  const { prices, price_source: source, league, location } = props.live;
  if (!prices?.updates) return [];
  if (prices.enabled && !prices.ninja_at && !prices.community_at && league?.id === null && league.list === 'unavailable') {
    return ['Sem cotações salvas · lista de ligas indisponível'];
  }

  const sources = source === 'community' ? ['ninja', 'community'] : ['ninja'];
  return sources.flatMap((key) => {
    const status = prices.updates[key];
    if (!status && !prices.refreshing) return [];
    const at = prices[`${key}_at`];
    const label = sources.length === 1 ? '' : key === 'ninja' ? 'poe.ninja · ' : 'Comunitário · ';
    if (status === 'loading') return [`${label}Buscando cotações…`];
    const categories = key === 'ninja' ? (prices.categories ?? []) : [];
    const oldest = categories.reduce((date, row) => (Date.parse(row.fetched_at) < Date.parse(date) ? row.fetched_at : date), at);
    const stamp = quoteTime(oldest);
    const period = oldest === at ? 'de' : 'desde';
    const saved = at && stamp !== 'sem cotação' ? `Cotações ${period} ${stamp}` : at ? 'Cotações salvas sem data' : 'Sem cotações salvas';
    if (status === 'pending') {
      const waiting = location === 'map' || location === 'loading' ? 'entram ao sair do mapa' : 'aguardam aplicação';
      return [`${label}${at ? `${saved} · novas` : 'Cotações baixadas ·'} ${waiting}`];
    }
    if (status === 'disabled') return [`${label}${saved} · atualização desligada`];
    if (status === 'failed' && !prices.refreshing) return [`${label}${saved} · atualização indisponível`];
    if (prices.refreshing && !at) return [`${label}Buscando cotações…`];
    if (status === 'failed') return [`${label}${saved} · tentando atualizar…`];
    return [];
  });
});
</script>

<template>
  <div v-if="notices.length" role="status" class="rounded-md border border-amber-400/25 bg-[#18181c]/90 text-amber-200 leading-snug">
    <p v-for="notice in notices" :key="notice">{{ notice }}</p>
  </div>
</template>
