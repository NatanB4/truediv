<script setup>
import { t } from '../i18n/index.js';

// Reveal line (F5): map profit against your median for that map and strategy
// ("▲ 2.0× your median on this map"). The engine only sends it with 5 or more maps in the sample.
// Arrow and sign in addition to color. The screen reader gets the whole sentence.
import { computed } from 'vue';
import { prefixOf } from '../confidence.js';
import { signed, fixed } from '../format.js';

const props = defineProps({
  // loot_revelation.median: { kind, ratio, delta, median, median_confidence, runs, level, area_name }.
  median: { type: Object, required: true },
  // In the subtitle below the big number: just the arrow and sentence, without the reference on the right.
  compact: Boolean,
});

const view = computed(() => {
  const m = props.median;
  const where = t('overlay.median.map'); // The level (when the sample is from the same level) goes in the title and the spoken text.
  if (m.kind === 'multiple') {
    return { arrow: '▲', tone: 'text-emerald-300', text: t('overlay.median.median', { value1: fixed(m.ratio, 1), where }) };
  }
  if (m.kind === 'even') return { arrow: '●', tone: 'text-slate-200', text: t('overlay.median.median2', { where }) };
  const above = m.kind === 'above';
  return {
    arrow: above ? '▲' : '▼',
    tone: above ? 'text-emerald-300' : 'text-profit-loss',
    text: t('overlay.median.median3', { value1: signed(m.delta), value2: above ? t('overlay.median.above') : t('overlay.median.below') }),
  };
});
const reference = computed(() => signed(props.median.median));
const referenceMark = computed(() => prefixOf({ level: props.median.median_confidence }));
const comparisonMark = computed(() => (props.median.kind === 'even' ? '' : referenceMark.value));
const scope = computed(() => (props.median.level != null ? t('overlay.median.tier', { level: props.median.level }) : ''));
const spoken = computed(() => {
  const comparison = `${comparisonMark.value ? t('common.approximately', { value: view.value.text }) : view.value.text}${scope.value}`;
  const value = referenceMark.value ? t('common.approximately', { value: reference.value }) : reference.value;
  return t('overlay.median.medianDivAcrossMaps', { comparison, value2: value, runs: props.median.runs });
});
</script>

<template>
  <div class="flex flex-wrap min-w-0 items-center gap-x-2" :title="t('overlay.median.mapsStrategy', { area_name: median.area_name, scope, runs: median.runs })">
    <span class="sr-only">{{ spoken }}</span>
    <span aria-hidden="true" :class="['shrink-0 text-[0.75em] leading-none', view.tone]">{{ view.arrow }}</span>
    <!-- Large text (160%): the reference moves down to the next line, and the sentence wraps to at most 2 lines without clipping. -->
    <span aria-hidden="true" :class="['flex-1 min-w-[11em] line-clamp-2 leading-snug font-medium', view.tone]">{{ comparisonMark + view.text }}</span>
    <span v-if="!compact" aria-hidden="true" class="ml-auto shrink-0 font-mono tabular-nums text-slate-300">{{
      t('overlay.median.median4', { value1: referenceMark + reference })
    }}</span>
  </div>
</template>
