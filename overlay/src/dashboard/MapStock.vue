<script setup>
import { number, fixed } from '../format.js';

import { isSingular, t } from '../i18n/index.js';

// Active strategy stock (state.map_stock): how many more maps the scanned inventory can pay for,
// item by item. Without a complete, fresh reading, show no number (only a prompt to scan).
import { computed } from 'vue';
import { stockRows, stockView } from '../stock.js';

const props = defineProps({
  stock: { type: Object, default: null },
});
const view = computed(() => stockView(props.stock));
const rows = computed(() => stockRows(props.stock));
const TONES = { good: 'text-emerald-300', warn: 'text-amber-200', bad: 'text-rose-300', quiet: 'text-slate-300' };
const qty = (n) => (Number.isInteger(n) ? number(n) : fixed(n, 1));
</script>

<template>
  <section
    v-if="view"
    class="rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02] px-4 py-2.5 text-[13px]"
    :aria-label="t('dashboard.mapStock.stockUpcomingMaps')"
  >
    <div class="flex items-baseline gap-2 min-w-0">
      <span class="label shrink-0">{{ t('dashboard.mapStock.stock') }}</span>
      <span :class="['font-medium truncate', TONES[view.tone]]" role="status">{{ view.text }}</span>
      <span class="ml-auto shrink-0 text-[12px] text-slate-400 truncate" :title="view.detail">{{ stock.profile }}</span>
    </div>
    <ul class="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-slate-300">
      <li v-for="row in rows" :key="row.id" :class="['tabular-nums', row.limiting && 'text-slate-100 font-medium']">
        {{ row.name }}
        <span class="font-mono">{{ t('dashboard.mapStock.perMap', { value1: row.have == null ? '—' : qty(row.have), value2: qty(row.need) }) }}</span>
        <span v-if="row.maps != null" class="text-slate-400"> · {{ row.maps }} {{ isSingular(row.maps) ? t('common.map') : t('common.maps') }}</span>
      </li>
      <li v-for="label in stock.unchecked" :key="`u-${label}`" class="text-slate-400" :title="t('dashboard.mapStock.outsideCatalogTruedivDoesCheckItem')">
        {{ t('dashboard.mapStock.unchecked', { label }) }}
      </li>
    </ul>
  </section>
</template>
