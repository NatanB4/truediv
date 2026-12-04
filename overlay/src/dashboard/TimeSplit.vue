<script setup>
import { isSingular, t } from '../i18n/index.js';

// Where time goes (F10): a tall segmented bar (map, Hideout, loading, deaths, and
// other) for the selected period, a legend with each part's duration, and on the right, the biggest
// Div/h loss ("without Hideout, +3.2 div/h"). Each segment opens a tooltip on hover and focus.
import { computed, inject, onBeforeUnmount, onMounted, ref } from 'vue';
import InfoPopover from './InfoPopover.vue';
import { durationWords } from '../format.js';
import { leftOutShort, leftOutText } from './stats.js';
import { PARTS, biggestLeak, gainText, pct, share } from './timeSplit.js';
import { ENGINE_WAIT } from '../engineTexts.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
const props = defineProps({
  // stats.periods[range].time or null until the engine sends it.
  time: { type: Object, default: null },
  waiting: Boolean,
});

const total = computed(() => props.time?.total || 0);
const measured = computed(() => props.time?.runs_measured || 0);
const parts = computed(() =>
  PARTS.map((part) => {
    const seconds = props.time?.seconds?.[part.key] || 0;
    return { ...part, seconds, ratio: share(seconds, total.value) };
  }),
);
const visible = computed(() => parts.value.filter((part) => part.seconds > 0));
const leak = computed(() => biggestLeak(props.time));
const deaths = computed(() => props.time?.deaths || 0);
const partial = computed(() => measured.value > 0 && measured.value < (props.time?.runs || 0));
const label = computed(() => visible.value.map((part) => `${part.label} ${durationWords(part.seconds)} (${pct(part.ratio)})`).join(', '));

// Label inside the segment only when it fits (from 7% of the bar). The rest stays in the legend and tooltip.
const fits = (part) => part.ratio >= 0.07;
const tip = ref(null);
function showTip(part, event) {
  const box = event.currentTarget.getBoundingClientRect();
  tip.value = {
    part,
    style: { left: `${Math.min(box.left + box.width / 2, window.innerWidth - 130)}px`, top: `${box.bottom + 6}px` },
  };
}
const hideTip = () => (tip.value = null);
onMounted(() => window.addEventListener('scroll', hideTip, true));
onBeforeUnmount(() => window.removeEventListener('scroll', hideTip, true));
const HELP = computed(() => [
  [t('dashboard.timeSplit.timeWindowPerMap'), t('dashboard.timeSplit.mapLoadsUntilNextMapLoads')],
  ...PARTS.map((part) => [part.label, part.hint]),
  [t('common.cost'), t('dashboard.timeSplit.howMuchDivHHideoutWould')],
]);
</script>

<template>
  <section class="shrink-0 rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02] px-4 pt-3 pb-3">
    <header class="flex items-center justify-between gap-3 h-7">
      <div class="flex items-center gap-1 min-w-0">
        <h3 class="text-[14px] font-semibold text-slate-100">{{ t('dashboard.timeSplit.whereTimeGoes') }}</h3>
        <InfoPopover :label="t('dashboard.timeSplit.howTimeSplit')" :items="HELP" />
        <span v-if="measured" class="ml-1 text-[12px] text-slate-300 truncate">
          {{ durationWords(total) }} {{ t('dashboard.timeSplit.in') }} {{ measured }} {{ isSingular(measured) ? t('common.map') : t('common.maps')
          }}<template v-if="partial"> {{ t('dashboard.timeSplit.olderMapsWithoutMeasurements', { value1: time.runs - measured }) }}</template
          >{{ leftOutShort(time) }}
        </span>
      </div>
      <p v-if="leak" class="shrink-0 text-[12px] text-slate-300">
        {{ t('dashboard.timeSplit.biggestLoss') }} <span class="font-medium text-slate-100">{{ leak.label }}</span> {{ t('dashboard.timeSplit.cost') }}
        <span class="font-mono tabular-nums text-slate-100">{{ leak.text }}</span>
      </p>
    </header>

    <p v-if="!measured" class="mt-2 text-[12px] leading-relaxed text-slate-300">
      <template v-if="waiting">{{ waitText(t('dashboard.timeSplit.loadingStatistics')) }}</template>
      <template v-else-if="time?.runs">{{ t('dashboard.timeSplit.mapsPeriodRecordedBeforeLoadingTime') }}</template>
      <template v-else-if="time?.left_out">{{ t('dashboard.timeSplit.breakdownAppearsMapClosesCompleteProfit', { value1: leftOutText(time) }) }}</template>
      <template v-else>{{ t('dashboard.timeSplit.closedMapsPeriod') }}</template>
    </p>

    <template v-else>
      <div class="mt-2 flex h-7 gap-0.5" role="img" :aria-label="t('dashboard.timeSplit.timePeriod', { label })">
        <div
          v-for="part in visible"
          :key="part.key"
          class="relative h-full min-w-[3px] rounded flex items-center overflow-hidden outline-none focus-visible:ring-2 focus-visible:ring-gold/70 focus-visible:ring-offset-1 focus-visible:ring-offset-card"
          :style="{ flexGrow: part.seconds, flexBasis: 0, background: part.color }"
          tabindex="0"
          :aria-label="`${part.label}: ${durationWords(part.seconds)}, ${pct(part.ratio)}`"
          :aria-describedby="tip?.part.key === part.key ? 'time-split-tip' : undefined"
          @mouseenter="showTip(part, $event)"
          @mouseleave="hideTip"
          @focus="showTip(part, $event)"
          @blur="hideTip"
        >
          <span v-if="fits(part)" class="pl-2 text-[12px] font-semibold tabular-nums" :style="{ color: part.ink }">{{ pct(part.ratio) }}</span>
        </div>
      </div>

      <ul class="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px]">
        <li v-for="part in parts" :key="part.key" class="flex items-center gap-2 whitespace-nowrap">
          <span class="w-2.5 h-2.5 rounded-sm" :style="{ background: part.color }" aria-hidden="true"></span>
          <span class="text-slate-300">{{ part.label }}</span>
          <span class="font-mono tabular-nums text-slate-100">{{ durationWords(part.seconds) }}</span>
          <span v-if="part.key === 'deaths'" class="text-slate-300">· {{ t('common.count.deaths', { count: deaths }) }}</span>
          <span v-else-if="!fits(part) && part.seconds" class="text-slate-300">· {{ pct(part.ratio) }}</span>
        </li>
      </ul>
    </template>

    <Teleport to="body">
      <div
        v-if="tip"
        id="time-split-tip"
        role="tooltip"
        class="ds12 fixed z-[80] w-[240px] -translate-x-1/2 px-3 py-2 rounded-lg bg-[#161b25] ring-1 ring-white/15 shadow-2xl text-[12px] text-slate-300 pointer-events-none"
        :style="tip.style"
      >
        <div class="flex items-center gap-2 font-semibold text-slate-100">
          <span class="w-2.5 h-2.5 rounded-sm" :style="{ background: tip.part.color }"></span>{{ tip.part.label }}
          <span class="ml-auto font-mono font-normal tabular-nums">{{ durationWords(tip.part.seconds) }} · {{ pct(tip.part.ratio) }}</span>
        </div>
        <p class="mt-1 leading-snug text-slate-300">{{ tip.part.hint }}</p>
        <p v-if="gainText(time, tip.part.key)" class="mt-1 text-slate-300">
          {{ t('dashboard.timeSplit.cost2') }} <span class="font-mono tabular-nums text-slate-100">{{ gainText(time, tip.part.key) }}</span>
          <span class="text-slate-300">{{ t('dashboard.timeSplit.divHHideoutWouldRiseMuch', { without: tip.part.without }) }}</span>
        </p>
      </div>
    </Teleport>
  </section>
</template>
