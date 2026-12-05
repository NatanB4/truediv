<script setup>
import { isSingular, t } from '../i18n/index.js';

// "Still noise?" (F9): median profit for each strategy with the 95% interval (engine
// bootstrap), on a shared scale including zero, and the verdict between the top two. Overlapping intervals
// mean the difference could still be luck. "~N more maps needed" is an estimate and says so.
import { computed } from 'vue';
import { CheckCircleIcon, ScaleIcon } from '@heroicons/vue/16/solid';
import { writable } from '../format.js';
import InfoPopover from './InfoPopover.vue';
import { axisTicks, decision, enough, profitText, rankStrategies, spanOf, strategyName } from './stats.js';

const props = defineProps({
  strategies: { type: Array, default: () => [] },
  // stats.periods[range].noise: { status, maps_needed, over_limit, first, second, ... } or null.
  noise: { type: Object, default: null },
});

const rows = computed(() =>
  rankStrategies(props.strategies).filter((row) => enough(row) && decision(row) != null && writable(row.p50_low) && writable(row.p50_high)),
);
const compared = (row) => props.noise && [props.noise.first, props.noise.second].includes(row.profile_id);
const scale = computed(() => {
  const values = rows.value.flatMap((row) => [row.p50_low, row.p50_high]);
  const lo = Math.min(0, ...values);
  const hi = Math.max(0, ...values);
  return { lo, hi, span: spanOf(lo, hi) };
});
const ticks = computed(() => axisTicks(scale.value.lo, scale.value.hi));
const at = (value) => `${(((value - scale.value.lo) / scale.value.span) * 100).toFixed(2)}%`;
const span = (row) => ({ left: at(row.p50_low), right: `calc(100% - ${at(row.p50_high)})` });
const tickText = (tick) => (tick === 0 ? '0' : tick > 0 ? `+${tick}` : `−${Math.abs(tick)}`);
const comparedName = (id, name) => strategyName({ profile_id: id, profile_name: props.strategies.find((row) => row.profile_id === id)?.profile_name ?? name });

const headline = computed(() => {
  const noise = props.noise;
  if (!noise) return null;
  const pair = `${comparedName(noise.first, noise.first_name)} × ${comparedName(noise.second, noise.second_name)}`;
  if (noise.status === 'real')
    return { real: true, title: t('dashboard.noiseVerdict.realDifference'), pair, detail: t('dashboard.noiseVerdict.intervalsDoOverlap') };
  let detail = t('dashboard.noiseVerdict.mediansTiedMoreMapsUnlikelySeparate');
  if (noise.maps_needed != null) {
    detail = noise.over_limit
      ? t('dashboard.noiseVerdict.moreThanMapsNeededTellEstimate')
      : t('dashboard.noiseVerdict.neededTellEstimatedTotalAcrossBoth', {
          maps_needed: noise.maps_needed,
          value2: isSingular(noise.maps_needed) ? t('common.map') : t('common.maps'),
        });
  }
  return { real: false, title: t('dashboard.noiseVerdict.stillInconclusive'), pair, detail };
});
const help = computed(
  () =>
    t('dashboard.noiseVerdict.rangeWhereTrueMedianProfitExpected') +
    t('dashboard.noiseVerdict.resamplingMapsRangesTwoStrategiesOverlap') +
    t('dashboard.noiseVerdict.chanceNumberMapsStillNeededAssumes'),
);
</script>

<template>
  <div v-if="rows.length" class="px-4 pt-3 pb-4 border-b border-white/[0.06]">
    <div class="flex items-center gap-1 label">
      {{ t('dashboard.noiseVerdict.medianProfitPerMapInterval') }}
      <InfoPopover :label="t('dashboard.noiseVerdict.whatIntervalMeans')" :text="help" />
    </div>

    <p
      v-if="headline"
      :class="[
        'mt-2 flex items-start gap-2 rounded-lg px-3 py-2 text-[12px] leading-snug ring-1',
        headline.real ? 'bg-emerald-400/[0.06] ring-emerald-400/20' : 'bg-white/[0.03] ring-white/10',
      ]"
      role="status"
    >
      <CheckCircleIcon v-if="headline.real" class="mt-px w-4 h-4 shrink-0 text-emerald-300" aria-hidden="true" />
      <ScaleIcon v-else class="mt-px w-4 h-4 shrink-0 text-slate-300" aria-hidden="true" />
      <span class="min-w-0">
        <span class="font-semibold text-slate-100">{{ headline.title }}</span>
        <span class="text-slate-300"> · {{ headline.pair }}: {{ headline.detail }}</span>
      </span>
    </p>

    <div class="mt-3 grid grid-cols-[minmax(80px,120px)_minmax(0,1fr)] gap-x-3">
      <span></span>
      <div class="relative h-4 mx-1">
        <span
          v-for="tick in ticks"
          :key="tick"
          class="absolute -translate-x-1/2 font-mono text-[11px] leading-4 text-slate-300 tabular-nums"
          :style="{ left: at(tick) }"
          >{{ tickText(tick) }}</span
        >
      </div>
      <template v-for="row in rows" :key="row.profile_id ?? 'none'">
        <span :class="['self-center text-[12px] truncate', compared(row) ? 'text-slate-100' : 'text-slate-300']" :title="strategyName(row)">{{
          strategyName(row)
        }}</span>
        <div
          class="relative h-7 mx-1"
          role="img"
          :aria-label="
            t('dashboard.noiseVerdict.medianProfitDivInterval', {
              value1: strategyName(row),
              value2: profitText(row, 'p50'),
              value3: profitText(row, 'p50_low'),
              value4: profitText(row, 'p50_high'),
            })
          "
        >
          <span class="absolute inset-y-0 w-px bg-white/30" :style="{ left: at(0) }"></span>
          <span class="absolute top-1/2 -translate-y-1/2 h-1.5 rounded-full bg-[#338ced]/45" :style="span(row)"></span>
          <span class="absolute top-1/2 w-0.5 h-3 -translate-y-1/2 -ml-px rounded-full bg-[#338ced]" :style="{ left: at(row.p50_low) }"></span>
          <span class="absolute top-1/2 w-0.5 h-3 -translate-y-1/2 -ml-px rounded-full bg-[#338ced]" :style="{ left: at(row.p50_high) }"></span>
          <span
            class="absolute top-1/2 w-2.5 h-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-slate-100 ring-2 ring-card"
            :style="{ left: at(row.p50) }"
          ></span>
        </div>
      </template>
    </div>
  </div>
</template>
