<script setup>
import { t } from '../i18n/index.js';

import BrandLogo from './BrandLogo.vue';
import ReadingRecordStatus from '../dashboard/ReadingRecordStatus.vue';
import { computed } from 'vue';
import {
  ArrowsPointingInIcon,
  ArrowsPointingOutIcon,
  Bars2Icon,
  ChartBarSquareIcon,
  Cog6ToothIcon,
  CursorArrowRaysIcon,
  EyeSlashIcon,
} from '@heroicons/vue/24/outline';
import { injectReducedMotion } from '../effects.js';
import { engineStartingText } from '../engineTexts.js';
import { MODE_LABEL, NEXT_MODE } from './modes.js';

const props = defineProps({
  hovered: Boolean,
  passthrough: Boolean,
  // With click-through on and the cursor over the bar, it receives mouse input and can be dragged.
  barHover: Boolean,
  mode: { type: String, default: 'extended' },
  location: { type: String, default: 'unknown' },
  statusText: { type: String, default: engineStartingText },
  icon: { type: String, default: null },
  // Active map time (shown on the right when the buttons are not hovered).
  time: { type: String, default: '' },
  // Short notice when switching modes ("Compact mode"), in place of the status.
  toast: { type: String, default: '' },
  // User text scale (1 = 100%).
  scale: { type: Number, default: 1 },
  live: { type: Object, default: () => ({}) },
});
const large = computed(() => props.scale > 1.2);
const reducedMotion = injectReducedMotion();
defineEmits(['settings', 'next-mode', 'dashboard', 'toggle-passthrough', 'hide']);

// Target mode icon: the button shows where it goes.
const ICONS = { extended: ArrowsPointingOutIcon, compact: ArrowsPointingInIcon, minimal: Bars2Icon };
const next = computed(() => NEXT_MODE[props.mode]);
const modeTitle = computed(() => t('overlay.header.currentModeClick', { value1: MODE_LABEL[props.mode], value2: MODE_LABEL[next.value] }));
const dotClass = computed(() => {
  const pulse = !reducedMotion.value ? 'animate-pulse motion-reduce:animate-none' : '';
  return { map: `bg-emerald-400 ${pulse}`, hideout: 'bg-sky-400', loading: `bg-amber-300 ${pulse}` }[props.location] || 'bg-slate-400';
});
const button = 'w-6 h-6 rounded-md flex items-center justify-center text-slate-300 hover:text-white hover:bg-white/10 transition-colors';
</script>

<template>
  <div :class="['drag shrink-0 border-b border-white/[0.08] transition-colors duration-150 motion-reduce:transition-none', barHover && 'bg-white/[0.06]']">
    <div class="relative flex items-center justify-between gap-2 px-[0.75em] py-[0.42em]">
      <div :class="['flex items-center gap-[0.55em] min-w-0', hovered && 'pr-[132px]']">
        <!-- With a notice, the name is hidden so the text fits in the status area. -->
        <!-- With large text (> 120%), only the brand symbol remains so the status fits. -->
        <BrandLogo v-if="!toast" size="xs" :variant="large ? 'mark' : 'lockup'" />
        <span class="flex items-center gap-[0.35em] text-[0.74em] text-[#d4d4d8] min-w-0" aria-live="polite">
          <span :class="['w-[0.42em] h-[0.42em] rounded-full shrink-0', dotClass]"></span>
          <span :class="['truncate', toast && 'text-white font-medium']">{{ toast || statusText }}</span>
        </span>
      </div>
      <span
        :class="[
          'flex items-center gap-[0.5em] font-mono text-[0.72em] text-[#a1a1aa] tabular-nums shrink-0 transition-opacity duration-150 motion-reduce:transition-none',
          hovered && 'opacity-0',
        ]"
      >
        <!-- The buttons disappear outside hover. Without this indicator, no one can tell click-through is on. -->
        <span v-if="passthrough" class="text-rose-300" role="img" :aria-label="t('overlay.header.clickThrough')"
          ><CursorArrowRaysIcon class="w-[1.3em] h-[1.3em]"
        /></span>
        {{ time || '–' }}
      </span>
      <!-- Opacity rather than display:none: the no-drag area has to exist so Windows can
         deliver mouse input to the app. Without it the bar becomes a drag area and the buttons disappear. -->
      <div
        :class="[
          'no-drag absolute right-[0.35em] top-1/2 -translate-y-1/2 flex items-center gap-0.5 transition-opacity duration-200 motion-reduce:transition-none',
          hovered ? 'opacity-100' : 'opacity-0',
        ]"
      >
        <button :class="button" :title="t('overlay.header.openDashboard')" :aria-label="t('overlay.header.openDashboard')" @click="$emit('dashboard')">
          <ChartBarSquareIcon class="w-4 h-4" />
        </button>
        <button :class="button" :title="modeTitle" :aria-label="modeTitle" @click="$emit('next-mode')"><component :is="ICONS[next]" class="w-4 h-4" /></button>
        <button
          :class="[button, passthrough ? '!text-rose-300 bg-rose-500/20 hover:!bg-rose-500/30' : '']"
          :title="t('overlay.header.clickThroughBarRemainsClickable')"
          :aria-label="t('overlay.header.clickThrough2')"
          :aria-pressed="passthrough"
          @click="$emit('toggle-passthrough')"
        >
          <CursorArrowRaysIcon class="w-4 h-4" />
        </button>
        <button :class="button" :title="t('settings.title')" :aria-label="t('settings.title')" @click="$emit('settings')">
          <Cog6ToothIcon class="w-4 h-4" />
        </button>
        <button :class="button" :title="t('overlay.header.hideOverlay')" :aria-label="t('overlay.header.hideOverlay')" @click="$emit('hide')">
          <EyeSlashIcon class="w-4 h-4" />
        </button>
      </div>
    </div>
    <ReadingRecordStatus :live="live" class="px-[0.75em] pb-1.5" />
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
