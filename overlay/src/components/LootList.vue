<script setup>
import { itemLabel } from '../itemLabels.js';
import { t } from '../i18n/index.js';

import { computed } from 'vue';
import { div, signed } from '../format.js';
import { isUnpriced, recordTitle } from '../quotes.js';
import LootIcon from './LootIcon.vue';

const props = defineProps({
  // Map in focus (current or last map while in the Hideout). Shows at most the 3 biggest drops.
  run: { type: Object, default: null },
});

const items = computed(() => (props.run?.loot || []).slice(0, 3));
</script>

<template>
  <section class="border-t border-white/[0.08] px-[0.75em] py-[0.45em] space-y-[0.22em]">
    <div
      v-for="item in items"
      :key="item.id"
      :title="t('overlay.lootList.openDashboardSuggestPrice', { value1: recordTitle(item, div) })"
      class="flex items-center justify-between gap-2 text-[0.75em]"
    >
      <span class="flex min-w-0 items-center gap-1.5">
        <LootIcon :src="item.icon" />
        <span class="truncate text-[#e4e4e7]" :title="itemLabel(item)">{{ itemLabel(item) }}</span>
        <span class="shrink-0 font-mono text-[#71717a]">×{{ item.quantity }}</span>
      </span>
      <!-- An unpriced item is not worth 0: it is excluded from the sum and shows a warning in place of its value. -->
      <span v-if="isUnpriced(item)" class="font-mono text-amber-200 tabular-nums shrink-0">{{ t('overlay.lootList.unpriced') }}</span>
      <span v-else class="font-mono text-[#f4f4f5] tabular-nums shrink-0">{{ signed(item.total) }}</span>
    </div>
    <div v-if="!items.length" class="text-[0.75em] text-[#71717a]">–</div>
  </section>
</template>
