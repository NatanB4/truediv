<script setup>
import { t } from '../i18n/index.js';

// Linha da revelação (F5): o lucro do mapa contra a sua mediana naquele mapa e estratégia
// ("▲ 2.0× a sua mediana neste mapa"). O motor só manda com 5 mapas ou mais na amostra.
// Seta e sinal além da cor; o leitor de tela recebe a frase inteira.
import { computed } from 'vue';
import { prefixOf } from '../confidence.js';
import { signed, fixed } from '../format.js';

const props = defineProps({
  // loot_revelation.median: { kind, ratio, delta, median, median_confidence, runs, level, area_name }.
  median: { type: Object, required: true },
  // No subtítulo do número grande: só a seta e a frase, sem a referência à direita.
  compact: Boolean,
});

const view = computed(() => {
  const m = props.median;
  const where = t('overlay.median.map'); // o nível (quando a amostra é do mesmo nível) vai no title e na fala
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
    <!-- Texto grande (160%): a referência desce para a linha de baixo e a frase quebra em até 2 linhas, sem cortar. -->
    <span aria-hidden="true" :class="['flex-1 min-w-[11em] line-clamp-2 leading-snug font-medium', view.tone]">{{ comparisonMark + view.text }}</span>
    <span v-if="!compact" aria-hidden="true" class="ml-auto shrink-0 font-mono tabular-nums text-slate-300">{{
      t('overlay.median.median4', { value1: referenceMark + reference })
    }}</span>
  </div>
</template>
