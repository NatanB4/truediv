<script setup>
import { t } from '../i18n/index.js';

// By level (F4): all maps in the period together, one level per row, to answer
// "Is level 80 more profitable than 79?" Div/h bars including Hideout on a shared scale with
// zero marked, and median profit per map alongside. Old maps (no level) at the end.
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
import { tooShort } from '../rates.js';
import { ENGINE_WAIT } from '../engineTexts.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
const props = defineProps({
  rows: { type: Array, default: () => [] },
  // stats.periods[range].level_noise: a level only wins when there is a "real difference".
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
// Bar from zero to the value. Negative bars are hatched (color is not the only cue).
const bar = (row) => {
  const value = decision(row);
  const [from, to] = value >= 0 ? [0, value] : [value, 0];
  return { left: `${pos(from).toFixed(2)}%`, width: `${Math.max(0.6, pos(to) - pos(from)).toFixed(2)}%` };
};
const best = computed(() => {
  const ranked = props.rows.filter((row) => ready(row) && row.level != null).sort((a, b) => decision(b) - decision(a));
  return ranked.length > 1 && props.noise?.status === 'real' ? ranked[0] : null;
});
const help = computed(() => t('dashboard.levelStats.mapAreaLevelReadGameLog') + t('dashboard.levelStats.combinesAllMapsStrategiesPeriodBar'));
const COLS = 'grid grid-cols-[minmax(104px,max-content)_44px_minmax(120px,1fr)_64px] gap-x-3 items-center';
</script>

<template>
  <section class="flex flex-col min-h-0 rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02]">
    <header class="flex items-center justify-between gap-3 px-4 h-11 border-b border-white/[0.06] shrink-0">
      <div class="flex items-center gap-1">
        <h3 class="text-[14px] font-semibold text-slate-100">{{ t('dashboard.levelStats.level') }}</h3>
        <InfoPopover :label="t('dashboard.levelStats.whatLevelMeans')" :text="help" />
      </div>
      <span class="text-[11px] text-slate-300">{{ t('dashboard.kpiCards.divHHideout') }}</span>
    </header>

    <div v-if="!rows.length" class="px-6 py-8 text-center text-[12px] leading-relaxed text-slate-300">
      <template v-if="waiting">{{ waitText(t('dashboard.levelStats.loadingStatistics')) }}</template>
      <template v-else>{{ t('dashboard.levelStats.mapsPeriod') }}</template>
    </div>

    <div v-else class="overflow-x-auto">
      <div :class="[COLS, 'sticky top-0 z-10 h-8 px-4 label bg-card border-b border-white/[0.06]']">
        <span>{{ t('dashboard.levelStats.level2') }}</span><span class="text-right">{{ t('dashboard.maps.title') }}</span
        ><span>{{ t('dashboard.kpiCards.divHHideout') }}</span>
        <span class="text-right whitespace-normal leading-tight">{{ t('dashboard.levelStats.medianProfit') }}</span>
      </div>
      <div v-for="row in rows" :key="row.level ?? 'none'" :class="[COLS, 'h-9 px-4 border-b border-white/[0.04]']">
        <span class="flex items-center gap-2 min-w-0">
          <span :class="['text-[13px] whitespace-nowrap', row.level == null ? 'italic text-slate-300' : 'text-slate-100']">
            {{ row.level == null ? t('dashboard.levelStats.level3') : levelText(row.level) }}
          </span>
          <span v-if="best === row" class="sr-only">{{ t('dashboard.levelStats.bestLevel') }}</span>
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
          row.level == null ? t('dashboard.levelStats.mapsBeforeLevelTracking') : enough(row) ? '—' : missingText(row.runs) + leftOutShort(row)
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
        <template v-if="someTooShort(rows)">{{ t('dashboard.levelStats.levelEntersComparisonAfterMin', { TOO_SHORT: tooShort() }) }}</template>
        <template v-else>{{ t('dashboard.levelStats.levelEntersComparisonAfterMaps', { MIN_RUNS }) }}</template>
      </p>
    </div>
  </section>
</template>
