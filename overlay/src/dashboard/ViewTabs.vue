<script setup>
import { computed } from 'vue';
import { t } from '../i18n/index.js';

// Window tabs (Maps | Statistics | Drops), in the header next to the period selector:
// they switch the whole area below the header. Same design as the period selector.
const props = defineProps({
  view: { type: String, required: true },
});
const emit = defineEmits(['update:view']);
const TABS = computed(() => [
  ['maps', t('dashboard.maps.title')],
  ['stats', t('dashboard.viewTabs.statistics')],
  ['drops', t('dashboard.tabs.drops')],
]);

// Arrow keys switch tabs. Home and End go to the first and last tabs (WAI-ARIA tabs pattern).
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
