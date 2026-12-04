<script setup>
import { t } from '../i18n/index.js';

// Estratégias decididas por uma métrica: barras de Div/h com Hideout (a maior em cima) e,
// embaixo, a tabela de detalhe. Só a coluna vencedora ganha o selo "Melhor"; nada de
// destaque por célula (custo baixo e jackpot não são mérito).
import { computed, inject } from 'vue';
import { TrophyIcon } from '@heroicons/vue/16/solid';
import { divDecimals, writable, fixed } from '../format.js';
import InfoPopover from './InfoPopover.vue';
import NoiseVerdict from './NoiseVerdict.vue';
import { tooShort } from '../rates.js';
import {
  MIN_RUNS,
  someTooShort,
  decision,
  decisionRate,
  enough,
  leftOutShort,
  leftOutText,
  markEstimate,
  missingText,
  percent,
  profitTitle,
  rankStrategies,
  rowRate,
  spanOf,
  strategyName,
} from './stats.js';
import { ENGINE_WAIT } from '../engineTexts.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
const props = defineProps({
  strategies: { type: Array, default: () => [] },
  // "Ainda é ruído?" entre as duas primeiras (stats.periods[range].noise).
  noise: { type: Object, default: null },
  waiting: Boolean,
});

// kind: 'count' | 'profit' (com sinal) | 'rate' (rowRate, igual ao veredito e às barras) | 'cost' | 'percent'.
// Lucro e custo usam as mesmas casas decimais na linha inteira.
const METRICS = [
  {
    key: 'runs',
    get label() {
      return t('dashboard.maps.title');
    },
    kind: 'count',
  },
  {
    key: 'p50',
    get label() {
      return t('dashboard.strategyCompare.medianProfit');
    },
    kind: 'profit',
    get hint() {
      return t('dashboard.strategyCompare.profitMiddleMapDivHalfEarned');
    },
  },
  {
    key: 'p50_interval',
    get label() {
      return t('dashboard.strategyCompare.interval');
    },
    kind: 'interval',
    get hint() {
      return t('dashboard.strategyCompare.rangeWhereTrueMedianProfitExpected');
    },
  },
  {
    key: 'base_p50',
    get label() {
      return t('dashboard.strategyCompare.withoutJackpots');
    },
    kind: 'profit',
    get hint() {
      return t('dashboard.strategyCompare.medianProfitWithoutJackpotsWhatStrategy');
    },
  },
  {
    key: 'div_per_hour_map',
    get label() {
      return t('dashboard.kpiCards.divHMaps');
    },
    kind: 'rate',
    get hint() {
      return t('dashboard.strategyCompare.profitPerHourCountingTimeInside');
    },
  },
  {
    key: 'div_per_hour_real',
    get label() {
      return t('dashboard.kpiCards.divHHideout');
    },
    kind: 'rate',
    get hint() {
      return t('dashboard.strategyCompare.profitPerHourIncludingTimeHideout');
    },
  },
  {
    key: 'jackpot_rate',
    get label() {
      return t('dashboard.strategyCompare.jackpotRate');
    },
    kind: 'percent',
    get hint() {
      return t('dashboard.strategyCompare.exceptionalMapsShareTotalJackpotsLuck');
    },
  },
  {
    key: 'avg_cost',
    get label() {
      return t('dashboard.strategyCompare.averageCost');
    },
    kind: 'cost',
    get hint() {
      return t('dashboard.strategyCompare.entryCostPerMapDiv');
    },
  },
];

const columns = computed(() => rankStrategies(props.strategies));
const ranked = computed(() => columns.value.filter((row) => enough(row) && decision(row) != null));
// Vencedor só com dois candidatos e com "diferença real" (intervalos de 95% sem se cruzar).
const winner = computed(() => (ranked.value.length > 1 && props.noise?.status === 'real' ? ranked.value[0] : null));

const bars = computed(() => {
  const max = spanOf(0, Math.max(0, ...ranked.value.map(decision)));
  return ranked.value.map((row) => ({ row, ratio: Math.max(0, decision(row)) / max }));
});

const texts = computed(() =>
  Object.fromEntries(
    METRICS.map((metric) => {
      const values = columns.value.map((row) => row[metric.key]);
      if (metric.kind === 'count') return [metric.key, values.map((v) => String(v ?? 0))];
      if (metric.kind === 'percent') return [metric.key, values.map(percent)];
      if (metric.kind === 'rate') return [metric.key, columns.value.map((row) => rowRate(row, metric.key).text)];
      if (metric.kind === 'interval') {
        // Mesmas casas nas duas pontas e em todas as colunas.
        const ends = columns.value.flatMap((row) => [row.p50_low, row.p50_high]).filter(writable);
        const decimals = Math.min(2, Math.max(0, ...ends.map(divDecimals)));
        const end = (v) => (!/[1-9]/.test(fixed(Math.abs(v), decimals)) ? fixed(Math.abs(v), decimals) : `${v < 0 ? '−' : '+'}${fixed(Math.abs(v), decimals)}`);
        return [
          metric.key,
          columns.value.map((row) =>
            !writable(row.p50_low) || !writable(row.p50_high)
              ? '—'
              : t('dashboard.strategyCompare.intervalValues', {
                  low: markEstimate(end(row.p50_low), row.rate_level),
                  high: markEstimate(end(row.p50_high), row.rate_level),
                }),
          ),
        ];
      }
      const decimals = Math.max(0, ...values.filter(writable).map(divDecimals));
      return [
        metric.key,
        columns.value.map((row) => {
          const v = row[metric.key];
          if (!writable(v)) return '—';
          const text = fixed(Math.abs(v), decimals);
          if (metric.kind === 'cost') return markEstimate(text, row.avg_cost_level);
          return markEstimate(!/[1-9]/.test(text) ? text : `${v < 0 ? '−' : '+'}${text}`, row.rate_level);
        }),
      ];
    }),
  ),
);
const key = (row) => row.profile_id ?? 'none';
function hint(metric, row) {
  if (metric.kind === 'rate') return rowRate(row, metric.key).title || undefined;
  if (metric.key === 'runs') return leftOutText(row) || undefined;
  if (metric.kind === 'profit') return profitTitle(row, metric.key);
  if (metric.kind === 'interval' && writable(row.p50_high)) return profitTitle(row, 'p50_low');
  if (metric.kind === 'cost' && row.avg_cost_level === 'approx' && writable(row.avg_cost)) {
    return t('dashboard.strategyCompare.estimatedCostLeastOneCostItem');
  }
}
const cell = (row) => ['px-3 py-2 text-right font-mono text-[12px] tabular-nums whitespace-nowrap', enough(row) ? 'text-slate-200' : 'text-slate-300 italic'];
</script>

<template>
  <section class="flex flex-col min-h-0 rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02]">
    <header class="flex items-center justify-between gap-3 px-4 h-11 border-b border-white/[0.06] shrink-0">
      <h3 class="text-[14px] font-semibold text-slate-100">{{ t('dashboard.strategyCompare.strategies') }}</h3>
      <span class="text-[11px] text-slate-300">{{ t('dashboard.kpiCards.divHHideout') }}</span>
    </header>

    <div v-if="!strategies.length" class="flex-1 flex items-center justify-center px-8 py-12 text-center text-[12px] leading-relaxed text-slate-300">
      <template v-if="waiting">{{ waitText(t('dashboard.strategyCompare.loadingStatistics')) }}</template>
      <template v-else>{{ t('dashboard.strategyCompare.strategiesMapsPeriodEachStrategyEnters', { MIN_RUNS }) }}</template>
    </div>

    <div v-else class="overflow-x-auto">
      <div v-if="bars.length" class="flex flex-col gap-2 px-4 pt-3 pb-4 border-b border-white/[0.06]">
        <div v-for="bar in bars" :key="key(bar.row)" class="grid grid-cols-[minmax(80px,120px)_minmax(0,1fr)] items-center gap-3">
          <span class="text-[12px] text-slate-300 truncate" :title="strategyName(bar.row)">{{ strategyName(bar.row) }}</span>
          <div class="flex items-center gap-2 min-w-0">
            <span class="h-3 rounded-r bg-[#34d399] shrink-0 min-w-px" :style="{ width: `calc((100% - 64px) * ${bar.ratio.toFixed(3)})` }"></span>
            <span class="font-mono text-[12px] text-slate-100 tabular-nums whitespace-nowrap">{{ decisionRate(bar.row).text }}</span>
          </div>
        </div>
      </div>
      <p v-else class="px-4 py-3 text-[12px] leading-relaxed text-slate-300 border-b border-white/[0.06]">
        <template v-if="someTooShort(strategies)">{{ t('dashboard.strategyCompare.chartAppearsAfterMin', { TOO_SHORT: tooShort() }) }}</template>
        <template v-else>{{ t('dashboard.strategyCompare.chartAppearsStrategyMapsPeriod', { MIN_RUNS }) }}</template>
      </p>
      <NoiseVerdict :strategies="strategies" :noise="noise" />

      <table class="w-full border-collapse text-left">
        <thead class="sticky top-0 z-10 bg-card">
          <tr class="border-b border-white/[0.06]">
            <th class="sticky left-0 z-10 bg-card pl-4 pr-3 py-2 label">{{ t('dashboard.strategyCompare.detail') }}</th>
            <th v-for="row in columns" :key="key(row)" class="min-w-[104px] px-3 py-2 text-right align-bottom font-normal">
              <span v-if="winner === row" class="inline-flex items-center gap-1 mb-1 px-2 h-5 rounded bg-gold/15 text-[11px] font-medium text-gold"
                ><TrophyIcon class="w-3 h-3" />{{ t('dashboard.strategyCompare.best') }}</span
              >
              <span class="block text-[12px] font-medium text-slate-100 truncate max-w-[160px] ml-auto" :title="strategyName(row)">{{
                strategyName(row)
              }}</span>
              <span v-if="!enough(row)" class="block text-[11px] italic text-slate-300 whitespace-nowrap">{{ missingText(row.runs) + leftOutShort(row) }}</span>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="metric in METRICS" :key="metric.key" class="border-b border-white/[0.04]">
            <th scope="row" class="sticky left-0 bg-card pl-4 pr-2 py-1 text-[12px] font-normal text-slate-300 whitespace-nowrap">
              <span class="flex items-center gap-1">
                {{ metric.label }}
                <InfoPopover v-if="metric.hint" :label="t('dashboard.strategyCompare.whatMeans', { label: metric.label })" :text="metric.hint" />
              </span>
            </th>
            <td v-for="(row, index) in columns" :key="key(row)" :class="cell(row)" :title="hint(metric, row)">
              {{ texts[metric.key][index] }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
