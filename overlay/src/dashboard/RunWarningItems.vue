<script setup>
import { computed, ref, useId } from 'vue';
import { ChevronDownIcon } from '@heroicons/vue/16/solid';
import { div } from '../format.js';
import { displayNumber, t } from '../i18n/index.js';
import { itemLabel } from '../itemLabels.js';
import InfoPopover from './InfoPopover.vue';
import { chip } from './ui.js';

const props = defineProps({ items: { type: Array, required: true } });
const limit = 5;
const listId = useId();
const expanded = ref(false);
const remaining = computed(() => props.items.length - limit);
const rows = computed(() => (expanded.value ? props.items : props.items.slice(0, limit)));
const hasRange = (item) => item.low != null && item.high != null;
</script>

<template>
  <ul :id="listId" class="my-1 flex flex-col gap-0.5">
    <li
      v-for="(item, index) in rows"
      :key="`${item.id}:${index}`"
      class="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 rounded-md bg-white/[0.02] px-2 py-1 text-[11px] text-slate-300"
    >
      <span class="min-w-0 wrap-anywhere text-slate-200">{{ itemLabel(item) }}</span>
      <span class="ml-auto flex flex-wrap items-baseline justify-end gap-x-2 font-mono tabular-nums">
        <span v-if="item.quantity != null">{{ t('dashboard.maps.review.itemQuantity', { quantity: displayNumber(item.quantity) }) }}</span>
        <span v-if="hasRange(item)" class="whitespace-nowrap">{{ t('dashboard.maps.review.priceRange', { low: div(item.low), high: div(item.high) }) }}</span>
      </span>
    </li>
  </ul>
  <div class="flex flex-wrap items-center gap-x-2">
    <button
      v-if="remaining > 0"
      type="button"
      :class="[chip, 'my-1 inline-flex min-h-7 items-center gap-1 text-[11px] focus-visible:outline-2 focus-visible:outline-gold']"
      :aria-controls="listId"
      :aria-expanded="String(expanded)"
      @click="expanded = !expanded"
    >
      {{ expanded ? t('dashboard.maps.review.showFewerItems') : t('dashboard.maps.review.moreItems', { count: displayNumber(remaining) }) }}
      <ChevronDownIcon :class="['size-3 shrink-0', expanded && 'rotate-180']" aria-hidden="true" />
    </button>
    <InfoPopover v-if="rows.some(hasRange)" :label="t('dashboard.maps.review.priceRangeHelpLabel')" :text="t('dashboard.maps.review.priceRangeHelp')" />
  </div>
</template>
