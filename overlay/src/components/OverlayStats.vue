<script setup>
import { t } from '../i18n/index.js';

import { computed } from 'vue';
import { XMarkIcon } from '@heroicons/vue/24/outline';
import { captureAlert } from '../capture.js';
import { costOnly, coverageNote, mapRate } from '../coverage.js';
import { useCountUp } from '../effects.js';
import { lootTip, staleBaseline, perTime, staleText } from '../format.js';
import { leagueLabel, listText, mixKind } from '../league.js';
import { ENTRY_ONLY, mapRateText, markedRate } from '../rates.js';
import CaptureStatus from './CaptureStatus.vue';
import HeroProfit from './HeroProfit.vue';

const props = defineProps({
  run: { type: Object, default: null },
  session: { type: Object, required: true },
  sessionLeagues: { type: Array, default: () => [] },
  strategy: { type: Object, default: null },
  profitReveal: { type: Object, default: null },
  rateSnapshot: { type: Object, default: null },
  celebrated: Boolean,
  icon: { type: String, default: null },
  tipDismissed: Boolean,
  extended: Boolean,
  warning: { type: String, default: '' },
  firstSession: Boolean,
  capture: { type: Object, default: null },
});
defineEmits(['dismiss-tip']);

const rateRun = computed(() => (props.rateSnapshot ? props.rateSnapshot.run : props.run));
const rateSession = computed(() => props.rateSnapshot?.session ?? props.session);
const sessionLeagueNote = computed(() => {
  const leagues = (props.rateSnapshot?.sessionLeagues ?? props.sessionLeagues).map(({ league }) => league);
  const kind = mixKind(leagues);
  if (kind === 'mixed') return t('overlay.stats.sessionLeagues', { leagues: listText([...new Set(leagues)].map(leagueLabel)) });
  return kind === 'legacy' ? t('dashboard.league.includesMapsRecordedLeague') : '';
});
const pending = computed(() => costOnly(props.run));
const runRateValue = computed(() => (rateRun.value && !pending.value ? mapRate(rateRun.value).value : null));
const sessionRateValue = computed(() => perTime(rateSession.value.rate_divine, rateSession.value.rate_map_seconds));
const runRate = useCountUp(() => runRateValue.value ?? 0);
const sessionRate = useCountUp(() => sessionRateValue.value ?? 0);
const runRateText = computed(() => (pending.value ? ENTRY_ONLY : mapRateText(rateRun.value, runRate.value)));
// The session rate marker is based on the maps included in the calculation (`rate_level`), not the session profit confidence.
const sessionRateText = computed(() =>
  markedRate(
    sessionRateValue.value == null ? null : sessionRate.value,
    rateSession.value.rate_map_seconds,
    rateSession.value.rate_level,
    rateSession.value.coverage?.left_out,
  ),
);
const coverage = computed(() => coverageNote(props.session.coverage));
const stale = computed(() => staleText(props.run));
const alert = computed(() => captureAlert(props.capture, { stale: Boolean(stale.value) }));
const staleNote = computed(() => (props.capture?.phase ? '' : stale.value));
const rateClass = computed(() =>
  !props.run || runRateText.value.state === 'none' || pending.value ? 'text-[#a1a1aa]' : runRateValue.value < 0 ? 'text-profit-loss' : 'text-emerald-300',
);
</script>

<template>
  <section class="relative">
    <div class="px-[0.75em] py-[0.55em]">
      <div class="flex items-center justify-between gap-2 text-[0.75em] text-[#a1a1aa]">
        <span class="min-w-0 truncate" :title="run?.name || undefined">{{ run?.name || '–' }}</span>
        <span class="font-mono text-[#d4d4d8] shrink-0 max-w-[48%] truncate" :title="strategy?.name || undefined">{{ strategy?.name || '–' }}</span>
      </div>

      <div class="mt-[0.2em] flex flex-wrap items-baseline gap-x-[0.4em] gap-y-[0.15em]">
        <HeroProfit
          v-if="run"
          :value="run.profit_divine || 0"
          :trigger="run.loot_divine || 0"
          :reveal="profitReveal"
          :celebrated="celebrated"
          :run-key="run.number"
          :icon="icon"
          :pending="pending"
          :confidence="run.confidence"
          size="text-[1.45em]"
        />
        <span v-else class="font-mono leading-none font-medium text-[1.45em] text-white tabular-nums">–</span>
        <span class="font-mono text-[0.78em] text-[#a1a1aa]">div</span>
        <span :class="['ml-auto font-mono text-[0.82em] tabular-nums shrink-0', rateClass]" :title="runRateText.title || t('overlay.stats.divHCurrentMap')">
          {{ t('overlay.stats.divH', { value1: run ? runRateText.text : '–' }) }}
        </span>
      </div>

      <div v-if="extended" class="mt-[0.35em] flex flex-wrap items-center justify-between gap-x-2 text-[0.72em] text-[#a1a1aa] font-mono tabular-nums">
        <span :title="sessionRateText.title || t('overlay.stats.sessionDivHMaps')">
          {{ t('overlay.stats.session') }}
          <template v-if="session.runs">{{ sessionRateText.text }}</template>
          <template v-else>–</template>
          div/h
        </span>
        <span>
          <template v-if="session.runs">{{ t('common.count.maps', { count: session.runs }) }}</template>
          <template v-else>–</template><span v-if="coverage" class="text-amber-300" :title="coverage.title" role="img" :aria-label="coverage.title">*</span>
        </span>
        <span v-if="sessionLeagueNote" class="basis-full text-amber-200">{{ sessionLeagueNote }}</span>
      </div>
    </div>

    <slot name="reveal" />

    <div v-if="alert" class="flex px-[0.75em] pb-[0.45em] text-[0.72em]">
      <CaptureStatus class="pointer-events-none" :capture="capture" :stale="Boolean(stale)" />
    </div>
    <div
      v-if="staleNote"
      class="mx-[0.75em] mb-[0.45em] flex items-start gap-1.5 rounded-md border border-amber-400/20 bg-[#18181c]/90 px-[0.55em] py-[0.3em] text-[0.72em] text-amber-200"
      role="note"
      :title="stale"
    >
      <span aria-hidden="true" class="font-semibold">!</span>
      <span class="line-clamp-2 leading-snug">{{ staleBaseline() }}</span>
    </div>
    <div
      v-if="warning"
      class="mx-[0.75em] mb-[0.45em] flex items-center gap-1.5 rounded-md border border-rose-400/25 bg-[#18181c]/90 px-[0.55em] py-[0.3em] text-[0.72em] text-rose-200"
      role="alert"
      :title="warning"
    >
      <span aria-hidden="true" class="font-semibold">!</span>
      <span class="truncate">{{ warning }}</span>
    </div>

    <slot name="notices" />
    <div
      v-if="extended && firstSession && !tipDismissed"
      class="flex items-start gap-2 border-t border-white/[0.08] px-[0.75em] py-[0.35em] text-[0.72em] leading-snug text-[#a1a1aa]"
      data-interactive="true"
    >
      <span class="flex-1 min-w-0">{{ lootTip() }}</span>
      <button
        class="shrink-0 w-5 h-5 -mr-0.5 rounded flex items-center justify-center text-[#a1a1aa] hover:text-white hover:bg-white/10"
        :title="t('overlay.stats.closeTip')"
        :aria-label="t('overlay.stats.closeTip')"
        @click="$emit('dismiss-tip')"
      >
        <XMarkIcon class="w-3 h-3" />
      </button>
    </div>
  </section>
</template>
