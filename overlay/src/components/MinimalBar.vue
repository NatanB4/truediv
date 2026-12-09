<script setup>
import { t } from '../i18n/index.js';

import { computed, ref } from 'vue';
import { ArrowsPointingOutIcon, ChartBarSquareIcon, CursorArrowRaysIcon } from '@heroicons/vue/24/outline';
import { injectReducedMotion, useCountUp } from '../effects.js';
import { div, duration } from '../format.js';
import { ENTRY_ONLY, mapRateText } from '../rates.js';
import HeroProfit from './HeroProfit.vue';
import CaptureStatus from './CaptureStatus.vue';
import { captureAlert } from '../capture.js';
import { costOnly, mapRate } from '../coverage.js';
import { BASE_FONT_PX } from '../settings.js';
import { MODE_LABEL, NEXT_MODE } from './modes.js';

// Minimal mode: the bar matches Storybook in every state. Warnings (capture and engine) and the map's ×N go below,
// centered without changing the width. Buttons appear on the right on hover, and the click-through button stays visible when enabled.
const props = defineProps({
  run: { type: Object, default: null },
  location: { type: String, default: 'unknown' },
  icon: { type: String, default: null },
  hovered: Boolean,
  passthrough: Boolean,
  scale: { type: Number, default: 1 },
  strategy: { type: Object, default: null },
  profitReveal: { type: Object, default: null },
  rateSnapshot: { type: Object, default: null },
  celebrated: Boolean,
  background: { type: Object, default: () => ({}) },
  capture: { type: Object, default: null },
  // Engine problem (useEngineHealth): the numbers in the bar are frozen.
  problem: { type: Object, default: null },
});
defineEmits(['next-mode', 'dashboard', 'toggle-passthrough']);

const reducedMotion = injectReducedMotion();
const stale = computed(() => Boolean(props.run?.stale_entries?.length));
const alert = computed(() => captureAlert(props.capture, { stale: stale.value }));
const bar = ref(null);
// Where the window still receives the mouse (App.vue): from the bottom of the bar down, clicks go to the game.
defineExpose({ barBottom: () => bar.value?.getBoundingClientRect().bottom ?? 0 });
const pending = computed(() => costOnly(props.run));
const rateRun = computed(() => (props.rateSnapshot ? props.rateSnapshot.run : props.run));
const rateValue = computed(() => (rateRun.value && !pending.value ? mapRate(rateRun.value).value : null));
const rate = useCountUp(() => rateValue.value ?? 0);
const rateText = computed(() => (pending.value ? ENTRY_ONLY : mapRateText(rateRun.value, rate.value)));
const rateClass = computed(() =>
  !props.run || rateText.value.state === 'none' || pending.value ? 'text-[#a1a1aa]' : rateValue.value < 0 ? 'text-rose-300' : 'text-emerald-300',
);
const dot = computed(() => {
  const pulse = !reducedMotion.value ? 'animate-pulse motion-reduce:animate-none' : '';
  return { map: `bg-emerald-400 ${pulse}`, hideout: 'bg-sky-400', loading: `bg-amber-300 ${pulse}` }[props.location] || 'bg-slate-400';
});
const modeTitle = computed(() => t('overlay.minimal.currentModeClick', { minimal: MODE_LABEL.minimal, value2: MODE_LABEL[NEXT_MODE.minimal] }));
const fade = 'transition-opacity duration-200 motion-reduce:transition-none';
const shown = (on) => (on ? 'opacity-100' : 'opacity-0');
const button = 'relative w-6 h-6 rounded-md flex items-center justify-center text-slate-300 hover:text-white hover:bg-white/10 transition-colors';
</script>

<template>
  <div class="inline-grid grid-cols-[auto_auto] items-center gap-x-1 w-max max-w-[596px]" :style="{ fontSize: `${BASE_FONT_PX * scale}px` }">
    <div
      ref="bar"
      class="drag self-start relative inline-flex flex-wrap min-w-0 items-center gap-[0.65em] px-[0.85em] py-[0.55em] rounded-xl ring-1 ring-white/15 shadow-xl whitespace-nowrap select-none"
      :style="background"
    >
      <div class="absolute inset-x-3 top-0 h-px bg-gradient-to-r from-transparent via-white/35 to-transparent" aria-hidden="true"></div>
      <span :class="['w-[0.45em] h-[0.45em] rounded-full shrink-0', dot]"></span>
      <span class="inline-flex items-baseline font-mono font-medium text-[1.15em]">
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
          size=""
          leading=""
        />
        <span v-else class="text-white tabular-nums">–</span>
        <span class="text-[0.72em] text-[#a1a1aa] ml-0.5">div</span>
      </span>
      <span class="font-mono text-[0.9em] text-[#d4d4d8] tabular-nums">{{ run ? duration(run.seconds) : '–' }}</span>
      <span :class="['font-mono text-[0.9em] tabular-nums', rateClass]" :title="rateText.title || t('overlay.minimal.divHCurrentMap')">
        {{ run ? rateText.text : '–' }}<span class="text-[#a1a1aa]">/h</span>
      </span>
      <span class="w-px h-[0.9em] bg-white/15 shrink-0" aria-hidden="true"></span>
      <span
        class="max-w-[96px] truncate font-sans text-[0.75em] text-[#d4d4d8]"
        :title="strategy ? t('overlay.minimal.strategyCostDiv', { name: strategy.name, value2: div(strategy.cost) }) : undefined"
        >{{ strategy?.name || '–' }}</span
      >
    </div>
    <!-- Always in the DOM (only hidden via opacity): the no-drag area passes mouse input through on hover. -->
    <div data-bar class="no-drag relative shrink-0 flex items-center gap-0.5 rounded-xl px-1.5 py-1">
      <div :class="['absolute inset-0 rounded-xl ring-1 ring-white/15 shadow-xl', fade, shown(hovered)]" :style="background" aria-hidden="true"></div>
      <button
        :class="[button, fade, shown(hovered)]"
        :title="t('overlay.minimal.openDashboard')"
        :aria-label="t('overlay.minimal.openDashboard')"
        @click="$emit('dashboard')"
      >
        <ChartBarSquareIcon class="w-4 h-4" />
      </button>
      <button :class="[button, fade, shown(hovered)]" :title="modeTitle" :aria-label="modeTitle" @click="$emit('next-mode')">
        <ArrowsPointingOutIcon class="w-4 h-4" />
      </button>
      <span :class="['relative rounded-md', fade, shown(hovered || passthrough)]" :style="passthrough && !hovered ? background : {}">
        <button
          :class="[button, passthrough ? '!text-rose-300 bg-rose-500/20' : '']"
          :title="t('overlay.minimal.clickThrough')"
          :aria-label="t('overlay.minimal.clickThrough')"
          :aria-pressed="passthrough"
          @click="$emit('toggle-passthrough')"
        >
          <CursorArrowRaysIcon class="w-4 h-4" />
        </button>
      </span>
    </div>
    <div v-if="problem || alert || run?.entries > 1" class="col-start-1 w-0 min-w-full mt-1 flex flex-col items-center gap-1 text-center pointer-events-none">
      <p
        v-if="problem"
        role="status"
        class="max-w-full px-[0.55em] py-[0.2em] rounded-md ring-1 ring-amber-300/40 bg-[#18181c]/90 text-amber-100 text-[0.75em] leading-snug font-medium"
      >
        {{ problem.title }} · {{ problem.kind === 'db_wait' || problem.showDetail ? problem.detail : t('overlay.minimal.figuresPaused') }}
      </p>
      <CaptureStatus v-if="alert" class="text-[0.75em] [&_.truncate]:whitespace-normal" :capture="capture" :stale="stale" variant="compact" />
      <!-- The ×N goes last so it does not move the warnings. -->
      <p
        v-if="run?.entries > 1"
        class="max-w-full px-[0.55em] py-[0.2em] rounded-md ring-1 ring-white/[0.08] bg-[#18181c]/85 text-[#d4d4d8] text-[0.75em] leading-snug"
      >
        <span class="font-mono">×{{ run.entries }}</span> {{ t('overlay.minimal.sameMap') }}
      </p>
    </div>
  </div>
</template>

<style scoped>
.drag {
  -webkit-app-region: drag;
}
.no-drag {
  -webkit-app-region: no-drag;
}
</style>
