<script setup>
// Liga das estatísticas e dos drops (W7): medianas e comparações nunca juntam ligas. Por padrão
// aparece a liga em uso; as outras com mapas (e os mapas antigos, sem liga registrada) ficam a
// um clique. É só um filtro da tela: não muda a liga em uso.
import { computed } from 'vue';
import { leagueTabs } from '../league.js';
import { leftOutShort, leftOutText } from './stats.js';

const props = defineProps({
  // stats.leagues ([{ league, runs }]), stats.league (a mostrada) e o id da liga em uso.
  buckets: { type: Array, default: () => [] },
  shown: { type: String, default: null },
  inUse: { type: String, default: null },
});
const emit = defineEmits(['select']);
const tabs = computed(() => leagueTabs(props.buckets, props.shown, props.inUse));
const maps = (count) => `${count} ${count === 1 ? 'mapa' : 'mapas'}`;
</script>

<template>
  <div v-if="tabs.length" class="shrink-0 flex items-center gap-2 min-w-0 text-[12px]" role="group" aria-label="Liga das estatísticas">
    <span class="label shrink-0">Liga</span>
    <div class="flex items-center gap-1 min-w-0 overflow-x-auto">
      <button
        v-for="tab in tabs"
        :key="tab.key"
        type="button"
        :aria-pressed="tab.active"
        :class="[
          'h-7 px-3 whitespace-nowrap rounded-md transition-colors',
          tab.active ? 'bg-white/10 text-slate-100' : 'bg-white/[0.03] text-slate-300 hover:bg-white/[0.08]',
        ]"
        :title="[tab.current ? 'Liga em uso' : 'Só para ver: não muda a liga em uso', leftOutText(tab)].filter(Boolean).join('\n')"
        @click="emit('select', tab.key)"
      >
        {{ tab.label }}<span v-if="tab.current" class="ml-1 text-slate-400">· em uso</span>
        <span class="ml-1 font-mono text-slate-400">{{ maps(tab.runs) + leftOutShort(tab) }}</span>
      </button>
    </div>
    <span class="shrink-0 text-slate-400 max-[1099px]:hidden">Cada liga é uma economia: as estatísticas nunca juntam duas.</span>
  </div>
</template>
