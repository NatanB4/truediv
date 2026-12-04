<script setup>
import { computed } from 'vue';
import { t } from '../i18n/index.js';

// Abas da janela (Mapas | Estatísticas | Drops), no cabeçalho ao lado do seletor de período:
// trocam a área inteira abaixo do cabeçalho. Mesmo desenho do seletor de período.
const props = defineProps({
  view: { type: String, required: true },
});
const emit = defineEmits(['update:view']);
const TABS = computed(() => [
  ['maps', t('dashboard.maps.title')],
  ['stats', t('dashboard.viewTabs.statistics')],
  ['drops', t('dashboard.tabs.drops')],
]);

// Setas trocam de aba; Home e End vão para a primeira e a última (padrão de abas da WAI-ARIA).
function onKey(event) {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
  event.preventDefault();
  const current = TABS.value.findIndex(([key]) => key === props.view);
  const index =
    { Home: 0, End: TABS.value.length - 1, ArrowRight: (current + 1) % TABS.value.length }[event.key] ?? (current + TABS.value.length - 1) % TABS.value.length;
  const next = TABS.value[index][0];
  emit('update:view', next);
  event.currentTarget.querySelector(`[data-tab="${next}"]`)?.focus();
}
</script>

<template>
  <div
    class="flex items-center h-9 rounded-lg bg-black/30 p-1 ring-1 ring-white/[0.06]"
    role="tablist"
    :aria-label="t('dashboard.viewTabs.view')"
    @keydown="onKey"
  >
    <button
      v-for="[key, label] in TABS"
      :key="key"
      :id="`view-tab-${key}`"
      role="tab"
      aria-controls="view-panel"
      :data-tab="key"
      :aria-selected="view === key"
      :tabindex="view === key ? 0 : -1"
      :class="[
        'h-7 px-3 max-[1099px]:px-2 whitespace-nowrap rounded-md text-[13px] transition-colors',
        view === key ? 'bg-white/10 text-slate-100' : 'text-slate-300 hover:text-slate-200',
      ]"
      @click="emit('update:view', key)"
    >
      {{ label }}
    </button>
  </div>
</template>
