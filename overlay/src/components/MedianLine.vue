<script setup>
// Linha da revelação (F5): o lucro do mapa contra a sua mediana naquele mapa e estratégia
// ("▲ 2.0× a sua mediana neste mapa"). O motor só manda com 5 mapas ou mais na amostra.
// Seta e sinal além da cor; o leitor de tela recebe a frase inteira.
import { computed } from 'vue';
import { prefixOf } from '../confidence.js';
import { signed } from '../format.js';

const props = defineProps({
  // loot_revelation.median: { kind, ratio, delta, median, median_confidence, runs, level, area_name }.
  median: { type: Object, required: true },
  // No subtítulo do número grande: só a seta e a frase, sem a referência à direita.
  compact: Boolean,
});

const view = computed(() => {
  const m = props.median;
  const where = 'neste mapa'; // o nível (quando a amostra é do mesmo nível) vai no title e na fala
  if (m.kind === 'multiple') {
    return { arrow: '▲', tone: 'text-emerald-300', text: `${m.ratio.toFixed(1)}× a sua mediana ${where}` };
  }
  if (m.kind === 'even') return { arrow: '●', tone: 'text-slate-200', text: `na sua mediana ${where}` };
  const above = m.kind === 'above';
  return {
    arrow: above ? '▲' : '▼',
    tone: above ? 'text-emerald-300' : 'text-profit-loss',
    text: `${signed(m.delta)} ${above ? 'acima' : 'abaixo'} da sua mediana`,
  };
});
const reference = computed(() => signed(props.median.median));
const referenceMark = computed(() => prefixOf({ level: props.median.median_confidence }));
const comparisonMark = computed(() => (props.median.kind === 'even' ? '' : referenceMark.value));
const scope = computed(() => (props.median.level != null ? ` no nível ${props.median.level}` : ''));
const spoken = computed(() => {
  const approximate = 'aproximadamente ';
  const comparison = `${comparisonMark.value ? approximate : ''}${view.value.text}${scope.value}`;
  const value = `${referenceMark.value ? approximate : ''}${reference.value}`;
  return `${comparison}. Sua mediana: ${value} div em ${props.median.runs} mapas.`;
});
</script>

<template>
  <div class="flex flex-wrap min-w-0 items-center gap-x-2" :title="`${median.area_name}${scope}: ${median.runs} mapas com esta estratégia`">
    <span class="sr-only">{{ spoken }}</span>
    <span aria-hidden="true" :class="['shrink-0 text-[0.75em] leading-none', view.tone]">{{ view.arrow }}</span>
    <!-- Texto grande (160%): a referência desce para a linha de baixo e a frase quebra em até 2 linhas, sem cortar. -->
    <span aria-hidden="true" :class="['flex-1 min-w-[11em] line-clamp-2 leading-snug font-medium', view.tone]">{{ comparisonMark + view.text }}</span>
    <span v-if="!compact" aria-hidden="true" class="ml-auto shrink-0 font-mono tabular-nums text-slate-300">mediana {{ referenceMark + reference }}</span>
  </div>
</template>
