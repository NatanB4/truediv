<script setup>
// Por nível (F4): todos os mapas do período juntos, um nível por linha, para responder
// "nível 80 compensa mais que 79?". Barras de Div/h com Hideout numa escala comum, com o
// zero marcado; a mediana do lucro por mapa ao lado. Mapas antigos (sem nível) no fim.
import { computed, inject } from 'vue';
import InfoPopover from './InfoPopover.vue';
import {
  MIN_RUNS,
  decision,
  decisionRate,
  enough,
  leftOutShort,
  leftOutText,
  levelText,
  missingText,
  profitText,
  profitTitle,
  someTooShort,
  spanOf,
} from './stats.js';
import { TOO_SHORT } from '../rates.js';
import { ENGINE_WAIT } from '../engineTexts.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
const props = defineProps({
  rows: { type: Array, default: () => [] },
  // stats.periods[range].level_noise: o nível só é coroado com "diferença real".
  noise: { type: Object, default: null },
  waiting: Boolean,
});

const ready = (row) => enough(row) && decision(row) != null;
const scale = computed(() => {
  const values = props.rows.filter(ready).map(decision);
  const lo = Math.min(0, ...values);
  const hi = Math.max(0, ...values);
  return { lo, span: spanOf(lo, hi) };
});
const pos = (value) => ((value - scale.value.lo) / scale.value.span) * 100;
// Barra do zero até o valor; negativa com hachura (não depende só da cor).
const bar = (row) => {
  const value = decision(row);
  const [from, to] = value >= 0 ? [0, value] : [value, 0];
  return { left: `${pos(from).toFixed(2)}%`, width: `${Math.max(0.6, pos(to) - pos(from)).toFixed(2)}%` };
};
const best = computed(() => {
  const ranked = props.rows.filter((row) => ready(row) && row.level != null).sort((a, b) => decision(b) - decision(a));
  return ranked.length > 1 && props.noise?.status === 'real' ? ranked[0] : null;
});
const HELP =
  'Nível da área do mapa, lido do log do jogo. O tier do waystone é o nível − 64 (T15 = 79). ' +
  'Junta todos os mapas e estratégias do período; a barra é a Div/h com Hideout.';
const COLS = 'grid grid-cols-[minmax(104px,max-content)_44px_minmax(120px,1fr)_64px] gap-x-3 items-center';
</script>

<template>
  <section class="flex flex-col min-h-0 rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02]">
    <header class="flex items-center justify-between gap-3 px-4 h-11 border-b border-white/[0.06] shrink-0">
      <div class="flex items-center gap-1">
        <h3 class="text-[14px] font-semibold text-slate-100">Por nível</h3>
        <InfoPopover label="O que é o nível" :text="HELP" />
      </div>
      <span class="text-[11px] text-slate-300">Div/h com Hideout</span>
    </header>

    <div v-if="!rows.length" class="px-6 py-8 text-center text-[12px] leading-relaxed text-slate-300">
      <template v-if="waiting">{{ waitText('Carregando as estatísticas…') }}</template>
      <template v-else>Nenhum mapa neste período.</template>
    </div>

    <div v-else class="overflow-x-auto">
      <div :class="[COLS, 'sticky top-0 z-10 h-8 px-4 label bg-card border-b border-white/[0.06]']">
        <span>Nível</span><span class="text-right">Mapas</span><span>Div/h com Hideout</span>
        <span class="text-right whitespace-normal leading-tight">Lucro mediano</span>
      </div>
      <div v-for="row in rows" :key="row.level ?? 'none'" :class="[COLS, 'h-9 px-4 border-b border-white/[0.04]']">
        <span class="flex items-center gap-2 min-w-0">
          <span :class="['text-[13px] whitespace-nowrap', row.level == null ? 'italic text-slate-300' : 'text-slate-100']">
            {{ row.level == null ? 'Sem nível' : levelText(row.level) }}
          </span>
          <span v-if="best === row" class="sr-only">(melhor nível)</span>
        </span>
        <span class="text-right font-mono text-[12px] tabular-nums text-slate-300" :title="leftOutText(row) || undefined">{{ row.runs }}</span>
        <div v-if="ready(row)" class="relative h-full min-w-0">
          <div class="absolute inset-y-0 left-0 right-[56px]">
            <span class="absolute inset-y-1.5 w-px bg-white/30" :style="{ left: `${pos(0).toFixed(2)}%` }"></span>
            <span
              :class="[
                'absolute top-1/2 -translate-y-1/2 h-2 rounded-sm',
                decision(row) < 0 ? 'hatch-negative' : best === row ? 'bg-emerald-400' : 'bg-emerald-400/70',
              ]"
              :style="bar(row)"
            ></span>
          </div>
          <span
            class="absolute inset-y-0 right-0 flex items-center font-mono text-[12px] tabular-nums text-slate-100"
            :title="decisionRate(row).title || undefined"
            >{{ decisionRate(row).text }}</span
          >
        </div>
        <span v-else class="text-[12px] italic text-slate-300 truncate" :title="(enough(row) && decisionRate(row).title) || undefined">{{
          row.level == null ? 'Mapas de antes da leitura do nível' : enough(row) ? '—' : missingText(row.runs) + leftOutShort(row)
        }}</span>
        <span
          class="text-right font-mono text-[12px] tabular-nums"
          :class="row.p50 == null ? 'text-slate-300' : 'text-slate-200'"
          :title="profitTitle(row, 'p50')"
        >
          {{ profitText(row, 'p50') }}
        </span>
      </div>
      <p v-if="rows.every((row) => !ready(row))" class="px-4 py-3 text-[12px] leading-relaxed text-slate-300">
        <template v-if="someTooShort(rows)">{{ TOO_SHORT }}: o nível entra na comparação a partir de 5 min.</template>
        <template v-else>Cada nível entra na comparação a partir de {{ MIN_RUNS }} mapas.</template>
      </p>
    </div>
  </section>
</template>
