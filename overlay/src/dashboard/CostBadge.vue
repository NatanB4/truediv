<script setup>
import { t } from '../i18n/index.js';

import { computed } from 'vue';
import { ArrowDownCircleIcon, ExclamationCircleIcon, MinusCircleIcon } from '@heroicons/vue/16/solid';

// The screen reader reads only the label (the badge is inside the row button). The sentence goes in the title.
// Map cost badge (Sprint 6): what the strategy expected versus what disappeared from the
// inventory before entering. Informational only. Cost is edited in the map panel.
const props = defineProps({
  check: { type: String, default: null },
  // With text: "Disappeared from inventory" next to the icon (cost panel). Without text: just the icon (table).
  // Disappearance does not prove spending (the item may have gone into the stash). The badge only reports what was seen.
  labeled: Boolean,
});
const BADGES = {
  // Neutral icon: disappearance does not confirm spending (green and ✓ are reserved for actual confirmation).
  confirmed: {
    icon: ArrowDownCircleIcon,
    color: 'text-slate-300',
    get label() {
      return t('dashboard.costBadge.removedInventory');
    },
    get detail() {
      return t('dashboard.costBadge.strategySCatalogItemsDisappearedInventory');
    },
  },
  unseen: {
    icon: MinusCircleIcon,
    color: 'text-slate-300',
    get label() {
      return t('dashboard.costBadge.stillInventory');
    },
    get detail() {
      return t('dashboard.costBadge.catalogItemsStrategyDisappearedInventoryWasn');
    },
  },
  partial: {
    icon: ExclamationCircleIcon,
    color: 'text-amber-300',
    get label() {
      return t('dashboard.costBadge.partiallyRemoved');
    },
    get detail() {
      return t('dashboard.costBadge.someStrategySCatalogItemsDisappeared');
    },
  },
};
const badge = computed(() => BADGES[props.check] || null);
const title = computed(() => badge.value && `${badge.value.label}. ${badge.value.detail}${props.labeled ? '' : t('dashboard.costBadge.openMapEditCost')}`);
</script>

<template>
  <span v-if="badge" :class="['inline-flex items-center gap-1 shrink-0', badge.color]" :title="title" role="img" :aria-label="badge.label">
    <component :is="badge.icon" class="w-3.5 h-3.5" />
    <span v-if="labeled" class="text-[11px]">{{ badge.label }}</span>
  </span>
</template>
