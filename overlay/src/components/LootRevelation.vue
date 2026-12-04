<script setup>
import { itemLabel } from '../itemLabels.js';
import { t } from '../i18n/index.js';

import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { injectReducedMotion, tierOf } from '../effects.js';
import { div } from '../format.js';
import { isUnpriced } from '../quotes.js';
import MedianLine from './MedianLine.vue';

const props = defineProps({
  result: { type: Object, required: true },
});
const emit = defineEmits(['progress', 'settle', 'done']);

const items = [...props.result.items].reverse();
const gross = items.reduce((sum, row) => sum + row.total, 0);
const biggest = items.at(-1);
const reference = props.result.reference_divine || 1;
const biggestTier = tierOf(biggest?.total, reference);
const hasBigDrop = biggestTier === 'gold' || biggestTier === 'red';
// Comparison with your median (F5): space for the line is reserved from the start (no jump in height)
// and it appears at the end of the count-up with the final profit. Hold the ending a little longer to give time to read.
const median = props.result.median || null;
const reducedMotion = injectReducedMotion();
// The moving part lasts at most ~3 s (item 31): up to 120 ms per item. The final pause is still.
const delay = Math.min(120, 2500 / Math.max(1, items.length));
const bigDropDuration = 300;
const index = ref(-1);
const finished = ref(false);
const total = ref(0);
const item = computed(() => (finished.value ? biggest : items[index.value]));
const bigDrop = computed(() => hasBigDrop && !finished.value && item.value === biggest);
const loss = computed(() => finished.value && props.result.profit_divine < 0);
const celebration = computed(() => finished.value && hasBigDrop && props.result.profit_divine > 0);

let timer;
function finish() {
  finished.value = true;
  emit('settle', celebration.value);
  const hold = (loss.value ? 3200 : hasBigDrop ? 5200 : 4200) + (median ? 1200 : 0);
  timer = setTimeout(() => emit('done'), hold);
}

function revealNext() {
  index.value += 1;
  const next = items[index.value];
  if (!next) {
    finish();
    return;
  }
  total.value += next.total;
  const remaining = gross - total.value;
  emit('progress', props.result.profit_divine - remaining, bigDrop.value ? bigDropDuration : delay);
  scheduleNext();
}

function scheduleNext() {
  const beforeBigDrop = hasBigDrop && index.value === items.length - 2;
  const duration = bigDrop.value ? bigDropDuration : delay;
  timer = setTimeout(revealNext, duration + (beforeBigDrop ? 220 : 0));
}

function showFinalResult() {
  clearTimeout(timer);
  total.value = gross;
  finish();
}

watch(reducedMotion, (reduce) => {
  if (reduce && !finished.value) showFinalResult();
});

if (reducedMotion.value || !items.length || props.result.profit_divine < 0) {
  showFinalResult();
} else {
  timer = setTimeout(revealNext, hasBigDrop && items.length === 1 ? 320 : 100);
}
onBeforeUnmount(() => clearTimeout(timer));
</script>

<template>
  <!-- Just below the main number: only the current item and its value. The total stays in the main number. -->
  <aside
    class="flex min-w-0 shrink-0 flex-col border-y border-white/[0.08] bg-ink/95 px-[0.75em] text-[0.75em]"
    :class="{ 'big-drop': bigDrop }"
    :aria-label="t('overlay.lootRevelation.lootReveal')"
    aria-live="polite"
  >
    <div class="flex h-9 min-w-0 items-center gap-2">
      <template v-if="item">
        <span v-if="finished" class="label shrink-0 !tracking-normal">{{ t('overlay.lootRevelation.biggestDrop') }}</span>
        <img
          v-if="item.icon"
          :src="item.icon"
          alt=""
          class="drop-icon size-[1.25em] shrink-0 object-contain"
          :class="{ 'drop-highlight': hasBigDrop && item === biggest }"
        />
        <span :class="['min-w-0 truncate text-slate-100', { 'text-profit-celebration': hasBigDrop && item === biggest }]" :title="itemLabel(item)">{{
          itemLabel(item)
        }}</span>
        <span v-if="!finished" class="shrink-0 font-mono text-slate-300">×{{ item.quantity }}</span>
        <!-- No price is not "+0": the item was counted as loot but excluded from the sum. -->
        <span v-if="isUnpriced(item)" class="ml-auto shrink-0 font-mono tabular-nums text-amber-200">{{ t('overlay.lootRevelation.unpriced') }}</span>
        <span
          v-else
          :class="['ml-auto shrink-0 font-mono font-semibold tabular-nums', hasBigDrop && item === biggest ? 'text-profit-celebration' : 'text-emerald-300']"
          >{{ finished ? div(item.total) : `+${div(item.total)}` }}</span
        >
      </template>
      <span v-else-if="finished" class="text-slate-300">{{ t('overlay.lootRevelation.dropsReturn') }}</span>
    </div>
    <div v-if="median" :class="['flex min-h-7 py-1 min-w-0 items-center border-t border-white/[0.08]', finished ? 'median-in' : 'invisible']">
      <MedianLine v-if="finished" class="w-full" :median="median" />
    </div>
  </aside>
</template>

<style scoped>
.median-in {
  animation: median-in 260ms ease-out;
}

@keyframes median-in {
  from {
    opacity: 0;
    transform: translateY(-3px);
  }
  to {
    opacity: 1;
    transform: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  .median-in {
    animation: none;
  }
}

.big-drop {
  color: var(--color-gold);
  animation: drop-flash 300ms ease-out;
}

.big-drop .drop-icon {
  animation: drop-icon-pulse 300ms ease-out;
}

.drop-highlight {
  filter: drop-shadow(0 0 2px var(--color-gold));
}

@keyframes drop-flash {
  20% {
    box-shadow: inset 0 0 18px color-mix(in srgb, currentColor 28%, transparent);
  }
  100% {
    box-shadow: inset 0 0 0 transparent;
  }
}

@keyframes drop-icon-pulse {
  20% {
    transform: scale(1.35);
    filter: drop-shadow(0 0 4px var(--color-gold));
  }
  100% {
    transform: scale(1);
  }
}
</style>
