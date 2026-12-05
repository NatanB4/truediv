<script setup>
import { t } from '../i18n/index.js';

// "Statistics" view: at the top, three verdicts (in place of session KPIs) and where
// time goes. Below, details by map (and level), by strategy (with "still noise?"), and by
// level. Everything is for the period selected in the header.
// At 1280 px and up, the panels sit side by side. Below that they stack. Panels grow
// with their content and only the view scrolls (no nested scrolling).
import { computed, inject } from 'vue';
import LevelStats from './LevelStats.vue';
import MapStats from './MapStats.vue';
import StrategyCompare from './StrategyCompare.vue';
import TimeSplit from './TimeSplit.vue';
import { tooShort } from '../rates.js';
import {
  MIN_RUNS,
  SMALL_SAMPLE,
  someTooShort,
  leftOutText,
  levelNoise,
  levelText,
  noiseText,
  profitText,
  profitTitle,
  rateLabel,
  strategyNoise,
  verdicts,
} from './stats.js';
import { ENGINE_WAIT } from '../engineTexts.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
const props = defineProps({
  // stats.periods[range] or null until the engine sends it.
  period: { type: Object, default: null },
});

const verdict = computed(() => verdicts(props.period));
const mapContext = computed(() => {
  const map = verdict.value.map;
  if (!map) return '';
  const strategy = t('dashboard.statsView.withStrategy', { strategy: map.strategy });
  return map.level == null ? strategy : `${strategy} · ${levelText(map.level)}`;
});
const waiting = computed(() => !props.period);
const leftOut = computed(() => leftOutText(props.period?.overall));
const typicalSummary = computed(() => {
  const overall = props.period?.overall;
  const range = `${t('dashboard.statsView.halfMapsBetween')} ${profitText(overall, 'p25')} ${t('dashboard.statsView.and')} ${profitText(overall, 'p75')}`;
  return leftOut.value ? `${range} · ${leftOut.value}` : range;
});
const typicalTitle = computed(() => {
  const estimate = profitTitle(props.period?.overall, 'p25');
  return estimate ? `${typicalSummary.value} · ${estimate}` : typicalSummary.value;
});
const openMaps = computed(() => {
  const count = props.period?.open_maps;
  if (!count) return '';
  const excluded = t('dashboard.maps.exclusions.excluded', { value1: t('common.count.maps', { count }) });
  return excluded + t('dashboard.maps.exclusions.progress');
});
const empty = computed(() => t('dashboard.statsView.shownMapsPeriod', { MIN_RUNS }));
const card = 'min-h-24 min-w-0 rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02] px-4 pt-3 pb-3 flex flex-col';
</script>

<template>
  <div class="flex-1 min-h-0 overflow-y-auto flex flex-col gap-4">
    <div class="grid grid-cols-3 gap-4 shrink-0">
      <article :class="card">
        <div class="label">{{ verdict.best?.uncertain ? t('dashboard.statsView.likelyBestStrategy') : t('dashboard.statsView.bestStrategy') }}</div>
        <template v-if="verdict.best">
          <div class="mt-1 flex items-baseline gap-2 min-w-0">
            <span :class="['num-display text-[24px] leading-7 truncate', verdict.best.uncertain ? 'text-slate-400' : 'text-slate-100']">{{
              verdict.best.name
            }}</span>
            <span class="shrink-0 font-mono text-[13px] text-slate-300" :title="verdict.best.rate.title || undefined">{{
              rateLabel(verdict.best.value, verdict.best.rate.text)
            }}</span>
          </div>
          <div v-if="verdict.best.uncertain && verdict.best.noise" class="mt-auto text-[12px] text-slate-300 truncate">{{ noiseText(verdict.best.noise) }}</div>
          <div v-else class="mt-auto text-[12px] text-slate-300 truncate">
            {{ verdict.best.note }}<template v-if="verdict.best.small"> {{ t('dashboard.statsView.smallSampleFewerThanMaps', { SMALL_SAMPLE }) }}</template>
          </div>
        </template>
        <div v-else class="mt-auto text-[12px] text-slate-300">
          {{
            waiting
              ? waitText(t('dashboard.statsView.loadingStatistics'))
              : someTooShort(period?.strategies)
                ? tooShort()
                : t('dashboard.statsView.requiresMapsSameStrategyCalculableDiv', { MIN_RUNS })
          }}
        </div>
      </article>

      <article :class="card">
        <div class="label">{{ verdict.map?.uncertain ? t('dashboard.statsView.likelyBestMap') : t('dashboard.statsView.bestMap') }}</div>
        <template v-if="verdict.map">
          <div class="mt-1 flex items-baseline gap-2 min-w-0">
            <span :class="['num-display text-[24px] leading-7 truncate', verdict.map.uncertain ? 'text-slate-400' : 'text-slate-100']">{{
              verdict.map.name
            }}</span>
            <span class="shrink-0 font-mono text-[13px] text-slate-300" :title="verdict.map.rate.title || undefined">{{
              rateLabel(verdict.map.value, verdict.map.rate.text)
            }}</span>
          </div>
          <!-- With noise, the notice comes first (it is never clipped). Context follows and stays in the title. -->
          <div
            v-if="verdict.map.uncertain && verdict.map.noise"
            class="mt-auto text-[12px] text-slate-300 truncate"
            :title="`${noiseText(verdict.map.noise)} · ${mapContext}`"
          >
            <span class="text-slate-300">{{ noiseText(verdict.map.noise) }}</span> · {{ mapContext }}
          </div>
          <div v-else class="mt-auto text-[12px] text-slate-300 truncate">{{ mapContext }}</div>
        </template>
        <div v-else class="mt-auto text-[12px] text-slate-300">
          {{
            waiting
              ? waitText(t('dashboard.statsView.loadingStatistics'))
              : someTooShort(period?.by_map)
                ? tooShort()
                : t('dashboard.statsView.requiresMapsSameTypeLevelStrategy', { MIN_RUNS })
          }}
        </div>
      </article>

      <article :class="card">
        <div class="label">{{ t('dashboard.statsView.typicalProfitPerMap') }}</div>
        <template v-if="verdict.typical">
          <div class="mt-1 flex items-baseline gap-2">
            <span class="num-display text-[24px] leading-7 text-slate-100" :title="profitTitle(period.overall, 'p50')">{{
              profitText(period.overall, 'p50')
            }}</span>
            <span class="text-[12px] text-slate-300">div</span>
          </div>
          <div class="mt-auto text-[12px] text-slate-300 wrap-break-word" :title="typicalTitle">{{ typicalSummary }}</div>
        </template>
        <div v-else class="mt-auto text-[12px] text-slate-300">
          {{ waiting ? waitText(t('dashboard.statsView.loadingStatistics')) : empty }}<template v-if="!waiting && leftOut"> · {{ leftOut }}</template>
        </div>
      </article>
    </div>

    <TimeSplit :time="period?.time ?? null" :waiting="waiting" />
    <p v-if="openMaps" class="-mt-2 text-[12px] text-slate-300">{{ openMaps }}</p>

    <div class="shrink-0 flex flex-col gap-4 xl:grid xl:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)] xl:items-start">
      <div class="flex flex-col gap-4">
        <MapStats :rows="period?.by_map || []" :waiting="waiting" />
        <LevelStats :rows="period?.by_level || []" :noise="levelNoise(period)" :waiting="waiting" />
      </div>
      <StrategyCompare :strategies="period?.strategies || []" :noise="strategyNoise(period)" :waiting="waiting" />
    </div>
  </div>
</template>
