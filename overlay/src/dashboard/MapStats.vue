<script setup>
import { t } from '../i18n/index.js';

// Profit range by map and by strategy: the middle half of maps (p25–p75) with the
// median, on a shared scale with an axis and an unbroken zero line. Sorted by Div/h including Hideout.
import { computed, inject, onBeforeUnmount, onMounted, ref } from 'vue';
import { SparklesIcon } from '@heroicons/vue/16/solid';
import { writable } from '../format.js';
import InfoPopover from './InfoPopover.vue';
import {
  glossary,
  MIN_RUNS,
  axisTicks,
  decisionRate,
  enough,
  groupByMap,
  leftOutShort,
  leftOutText,
  levelText,
  missingText,
  profitText,
  profitTitle,
  rowRate,
  spanOf,
  strategyName,
} from './stats.js';
import { ENGINE_WAIT } from '../engineTexts.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
const props = defineProps({
  rows: { type: Array, default: () => [] },
  // The engine has not sent `stats` yet, so we cannot say there are no maps.
  waiting: Boolean,
});

const groups = computed(() => groupByMap(props.rows));
const hasRange = (row) => enough(row) && [row.p25, row.p50, row.p75].every(writable);

// One scale for all bars, always including zero.
const scale = computed(() => {
  const values = props.rows.filter(hasRange).flatMap((row) => [row.p25, row.p75]);
  const lo = Math.min(0, ...values);
  const hi = Math.max(0, ...values);
  return { lo, hi, span: spanOf(lo, hi) };
});
const ticks = computed(() => axisTicks(scale.value.lo, scale.value.hi));
const pos = (value) => ((value - scale.value.lo) / scale.value.span) * 100;
const at = (value) => `${pos(value).toFixed(2)}%`;
const segment = (from, to) => (to > from ? { left: at(from), width: `${(pos(to) - pos(from)).toFixed(2)}%` } : null);
const negative = (row) => segment(row.p25, Math.min(row.p75, 0));
const positive = (row) => segment(Math.max(row.p25, 0), row.p75);
// End labels anchored to the range: the low value sits left of the start and the high value right of the end.
const lowStyle = (row) => ({ right: `calc(${(100 - pos(row.p25)).toFixed(2)}% + 4px)` });
const highStyle = (row) => ({ left: `calc(${pos(row.p75).toFixed(2)}% + 4px)` });
const medianStyle = (row) => {
  const left = pos(row.p50);
  return { left: `${left.toFixed(2)}%`, transform: `translateX(${left < 6 ? '0' : left > 94 ? '-100%' : '-50%'})` };
};

// Custom tooltip (row hover and focus), fixed in place so scrolling does not clip it.
const tip = ref(null);
function showTip(row, event) {
  const box = event.currentTarget.getBoundingClientRect();
  const below = box.bottom + 160 < window.innerHeight;
  tip.value = {
    row,
    style: {
      left: `${Math.min(box.left + 120, window.innerWidth - 268)}px`,
      top: `${below ? box.bottom + 4 : box.top - 4}px`,
      transform: below ? 'none' : 'translateY(-100%)',
    },
  };
}
const hideTip = () => (tip.value = null);
// The view scrolls (not the panel): any scroll closes the fixed tooltip.
onMounted(() => window.addEventListener('scroll', hideTip, true));
onBeforeUnmount(() => window.removeEventListener('scroll', hideTip, true));

const COLS = 'grid grid-cols-[minmax(104px,1fr)_44px_minmax(220px,2.6fr)_68px_60px_76px] gap-x-3';
const cellRight = 'flex items-center justify-end font-mono text-[12px] tabular-nums';
</script>

<template>
  <section class="flex flex-col min-h-0 rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02]">
    <header class="flex items-center justify-between gap-3 pl-4 pr-3 h-11 border-b border-white/[0.06] shrink-0">
      <div class="flex items-center gap-1">
        <h3 class="text-[14px] font-semibold text-slate-100">{{ t('dashboard.maps.stats.map') }}</h3>
        <InfoPopover :label="t('dashboard.maps.stats.whatEachTermMeans')" :items="glossary()" />
      </div>
      <div class="flex items-center gap-3 text-[11px] text-slate-300" aria-hidden="true">
        <span class="flex items-center gap-2"
          ><span class="w-3 h-2 rounded-sm bg-emerald-400/70"></span>{{ t('dashboard.maps.stats.typicalRangeHalfMaps') }}</span
        >
        <span class="flex items-center gap-2"><span class="w-0.5 h-3 rounded-full bg-slate-100"></span>{{ t('dashboard.maps.stats.median') }}</span>
      </div>
    </header>

    <div v-if="!groups.length" class="flex-1 flex items-center justify-center px-8 py-12 text-center text-[12px] leading-relaxed text-slate-300">
      <template v-if="waiting">{{ waitText(t('dashboard.maps.stats.loadingStatistics')) }}</template>
      <template v-else>{{ t('dashboard.maps.stats.mapsPeriodMapSProfitRange', { MIN_RUNS }) }}</template>
    </div>

    <div v-else class="overflow-x-auto" @scroll="hideTip">
      <div class="min-w-[620px] pb-1">
        <div :class="[COLS, 'sticky top-0 z-10 h-11 px-4 label bg-card border-b border-white/[0.06]']">
          <span class="self-end pb-2">{{ t('dashboard.maps.stats.strategy') }}</span>
          <span class="self-end pb-2 text-right">{{ t('dashboard.maps.title') }}</span>
          <div class="relative">
            <span class="absolute left-0 top-1.5">{{ t('dashboard.maps.stats.profitPerMapDiv') }}</span>
            <div class="absolute inset-x-10 bottom-0 top-0">
              <span
                v-for="tick in ticks"
                :key="tick"
                class="absolute bottom-1.5 -translate-x-1/2 font-mono text-[11px] font-normal tracking-normal text-slate-300 tabular-nums"
                :style="{ left: at(tick) }"
                >{{ tick === 0 ? '0' : tick > 0 ? `+${tick}` : `−${Math.abs(tick)}` }}</span
              >
            </div>
          </div>
          <span class="self-end pb-1 text-right whitespace-normal [&:lang(ja)]:whitespace-nowrap leading-tight">{{
            t('dashboard.maps.stats.withoutJackpots')
          }}</span>
          <span class="self-end pb-2 text-right">{{ t('dashboard.maps.stats.jackpots') }}</span>
          <span class="self-end pb-1 text-right whitespace-normal leading-tight">{{ t('dashboard.kpiCards.divHHideout') }}</span>
        </div>

        <div v-for="group in groups" :key="group.area" class="border-b border-white/[0.04]">
          <div :class="[COLS, 'h-8 px-4']">
            <span class="col-span-2 flex items-end gap-2 pb-1 min-w-0 text-[13px] font-medium text-slate-200">
              <span class="truncate">{{ group.name }}</span>
              <span v-if="group.level != null" class="shrink-0 text-[12px] font-normal text-slate-300">{{ levelText(group.level) }}</span>
            </span>
            <div class="relative">
              <div class="absolute inset-x-10 inset-y-0"><span class="absolute inset-y-0 w-px bg-white/30" :style="{ left: at(0) }"></span></div>
            </div>
          </div>
          <div
            v-for="row in group.rows"
            :key="row.profile_id ?? 'none'"
            :class="[
              COLS,
              'h-11 px-4 outline-none',
              hasRange(row) && 'hover:bg-white/[0.03] focus-visible:bg-white/[0.04] focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-gold/50',
            ]"
            :tabindex="hasRange(row) ? 0 : undefined"
            @mouseenter="hasRange(row) && showTip(row, $event)"
            @mouseleave="hideTip"
            @focus="hasRange(row) && showTip(row, $event)"
            @blur="hideTip"
          >
            <span class="min-w-0 flex items-center pl-2 text-[12px] text-slate-300 truncate">{{ strategyName(row) }}</span>
            <span :class="[cellRight, 'text-slate-300']" :title="leftOutText(row) || undefined">{{ row.runs ?? 0 }}</span>

            <div class="relative" :title="hasRange(row) ? profitTitle(row, 'p50') : undefined">
              <div class="absolute inset-x-10 inset-y-0">
                <span class="absolute inset-y-0 w-px bg-white/30" :style="{ left: at(0) }"></span>
                <template v-if="hasRange(row)">
                  <span
                    class="absolute top-1 text-[12px] font-semibold leading-4 text-slate-100 font-mono tabular-nums whitespace-nowrap"
                    :style="medianStyle(row)"
                  >
                    {{ profitText(row, 'p50') }}
                  </span>
                  <div class="absolute inset-x-0 top-6 h-2 rounded-full bg-white/[0.06]">
                    <span v-if="negative(row)" class="absolute inset-y-0 rounded-l-sm hatch-negative" :style="negative(row)"></span>
                    <span
                      v-if="positive(row)"
                      :class="['absolute inset-y-0 rounded-r-sm bg-emerald-400/70', !negative(row) && 'rounded-l-sm']"
                      :style="positive(row)"
                    ></span>
                    <span class="absolute -top-1 w-0.5 h-4 -ml-px rounded-full bg-slate-100" :style="{ left: at(row.p50) }"></span>
                  </div>
                  <span
                    class="absolute z-10 top-[21px] px-1 rounded-sm bg-card font-mono text-[11px] leading-[14px] text-slate-300 tabular-nums"
                    :style="lowStyle(row)"
                    >{{ profitText(row, 'p25') }}</span
                  >
                  <span
                    class="absolute z-10 top-[21px] px-1 rounded-sm bg-card font-mono text-[11px] leading-[14px] text-slate-300 tabular-nums"
                    :style="highStyle(row)"
                    >{{ profitText(row, 'p75') }}</span
                  >
                </template>
              </div>
              <span v-if="!hasRange(row)" class="absolute inset-y-0 left-0 flex items-center text-[12px] italic text-slate-300 bg-card/80 pr-2">{{
                enough(row) ? '—' : missingText(row.runs) + leftOutShort(row)
              }}</span>
            </div>

            <template v-if="hasRange(row)">
              <span :class="[cellRight, 'text-slate-200']" :title="profitTitle(row, 'base_p50')">{{ profitText(row, 'base_p50') }}</span>
              <span :class="[cellRight, 'gap-1', row.jackpots ? 'text-slate-200' : 'text-slate-300']">
                <SparklesIcon v-if="row.jackpots" class="w-3 h-3 text-gold" />{{ row.jackpots || '—' }}
              </span>
              <span :class="[cellRight, 'text-slate-100']" :title="decisionRate(row).title || undefined">{{ decisionRate(row).text }}</span>
            </template>
          </div>
        </div>
      </div>
    </div>

    <Teleport to="body">
      <div
        v-if="tip"
        role="tooltip"
        class="ds12 fixed z-[80] w-[260px] px-3 py-2 rounded-lg bg-[#161b25] ring-1 ring-white/15 shadow-2xl text-[12px] text-slate-300 pointer-events-none"
        :style="tip.style"
      >
        <div class="mb-1 font-semibold text-slate-100 truncate">
          {{ tip.row.area_name || tip.row.area }}<template v-if="tip.row.area_level != null"> · {{ levelText(tip.row.area_level) }}</template> ·
          {{ strategyName(tip.row) }}
        </div>
        <dl class="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 font-mono tabular-nums">
          <dt class="font-sans text-slate-300">{{ t('dashboard.maps.title') }}</dt>
          <dd class="text-right">{{ tip.row.runs }}{{ leftOutShort(tip.row) }}</dd>
          <dt class="font-sans text-slate-300">{{ t('dashboard.maps.stats.typicalRange') }}</dt>
          <dd class="text-right">{{ profitText(tip.row, 'p25') }} {{ t('dashboard.maps.stats.to') }} {{ profitText(tip.row, 'p75') }} div</dd>
          <dt class="font-sans text-slate-300">{{ t('dashboard.maps.stats.median2') }}</dt>
          <dd class="text-right text-slate-100">{{ profitText(tip.row, 'p50') }} div</dd>
          <dt class="font-sans text-slate-300">{{ t('dashboard.maps.stats.withoutJackpots') }}</dt>
          <dd class="text-right">{{ tip.row.base_p50 == null ? '—' : `${profitText(tip.row, 'base_p50')} div` }}</dd>
          <dt class="font-sans text-slate-300">{{ t('dashboard.maps.stats.jackpots') }}</dt>
          <dd class="text-right">{{ tip.row.jackpots || 0 }}</dd>
          <dt class="font-sans text-slate-300">{{ t('dashboard.kpiCards.divHHideout') }}</dt>
          <dd class="text-right">{{ rowRate(tip.row, 'div_per_hour_real').text }}</dd>
          <dt class="font-sans text-slate-300">{{ t('dashboard.kpiCards.divHMaps') }}</dt>
          <dd class="text-right">{{ rowRate(tip.row, 'div_per_hour_map').text }}</dd>
        </dl>
      </div>
    </Teleport>
  </section>
</template>
