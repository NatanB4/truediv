<script setup>
import { t } from '../i18n/index.js';

import { ref } from 'vue';
import { BASE_LABEL } from '../capture.js';
import { div, date, clock } from '../format.js';

// Baseline for each map entry: the inventory reading taken before entering. If it was missing
// or stale, the player chooses another reading and the loot for that entry is recalculated.
defineProps({
  entries: { type: Array, default: () => [] },
  // Map entries (same seed): when there is more than one, each row says which entry it is.
  total: { type: Number, default: 1 },
});
const emit = defineEmits(['choose', 'reset']);

const SOURCE = {
  get passiva() {
    return t('dashboard.maps.baseline.inventoryOpenedHideout');
  },
  get volta() {
    return t('dashboard.maps.baseline.returnMap');
  },
};
const open = ref(null); // Entry with the list open.
const when = (iso) => {
  return `${date(iso, { day: '2-digit', month: '2-digit' })} ${clock(iso)}`;
};
const status = (entry) => (entry.manual ? t('dashboard.maps.baseline.manuallySelectedBaseline') : BASE_LABEL[entry.kind]);
const button = 'h-7 px-3 rounded-md text-[11px] font-medium transition-colors';
</script>

<template>
  <div class="flex flex-col gap-2">
    <h3 class="text-[12px] font-semibold text-slate-200">{{ t('dashboard.maps.baseline.lootBaseline') }}</h3>
    <div v-for="entry in entries" :key="entry.entry" class="flex flex-col gap-2">
      <div class="flex items-center justify-between gap-2">
        <span class="text-[12px] text-slate-300">
          <span v-if="total > 1">{{ t('dashboard.maps.baseline.entry', { entry: entry.entry }) }} </span>
          <span :class="entry.manual ? 'text-sky-300' : entry.kind === 'fresh' ? 'text-slate-300' : 'text-amber-300'">{{ status(entry) }}</span>
          <span v-if="entry.kind !== 'none' || entry.manual" class="ml-1 font-mono text-slate-300">{{
            t('dashboard.maps.baseline.loot', { value1: div(entry.loot_divine) })
          }}</span>
        </span>
        <span class="flex items-center gap-1">
          <button v-if="entry.manual" :class="[button, 'text-slate-300 hover:bg-white/[0.06]']" @click="emit('reset', entry.entry)">
            {{ t('dashboard.maps.baseline.returnAutomatic') }}
          </button>
          <button
            data-focus="choose-base"
            v-if="entry.candidates.length"
            :class="[button, open === entry.entry ? 'bg-white/10 text-slate-100' : 'ring-1 ring-white/10 text-slate-200 hover:bg-white/[0.06]']"
            :aria-expanded="open === entry.entry"
            @click="open = open === entry.entry ? null : entry.entry"
          >
            {{ t('dashboard.maps.baseline.chooseBaseline') }}
          </button>
        </span>
      </div>
      <p v-if="!entry.candidates.length" class="text-[11px] text-slate-300">{{ t('dashboard.maps.baseline.previousCapturesAvailableSelect') }}</p>
      <ul
        v-if="open === entry.entry"
        class="flex flex-col rounded-lg ring-1 ring-white/[0.08] divide-y divide-white/[0.05] overflow-hidden"
        :aria-label="t('dashboard.maps.baseline.capturesBeforeEntry', { entry: entry.entry })"
      >
        <li v-for="read in entry.candidates" :key="read.read_id">
          <button
            :class="[
              'w-full flex items-center gap-3 px-3 py-2 text-left transition-colors',
              read.read_id === entry.base_read_id ? 'bg-gold/[0.08]' : 'hover:bg-white/[0.04]',
            ]"
            :aria-current="read.read_id === entry.base_read_id ? 'true' : undefined"
            @click="
              emit('choose', { entry: entry.entry, read_id: read.read_id });
              open = null;
            "
          >
            <span class="w-[86px] shrink-0 font-mono text-[11px] text-slate-300">{{ when(read.at) }}</span>
            <span class="flex-1 min-w-0 text-[11px] text-slate-300 truncate">{{ SOURCE[read.source] || read.source }}</span>
            <span class="flex items-center gap-1 shrink-0">
              <img
                v-for="item in read.top.filter((i) => i.icon)"
                :key="item.name"
                :src="item.icon"
                :alt="item.name"
                :title="`${item.name} ×${item.quantity}`"
                class="w-4 h-4 object-contain"
              />
            </span>
            <span class="shrink-0 text-right font-mono text-[11px] text-slate-200">{{
              read.value_divine == null ? t('dashboard.maps.baseline.unknownValue') : div(read.value_divine)
            }}</span>
            <span v-if="read.read_id === entry.base_read_id" class="w-12 shrink-0 text-right text-[11px] text-gold">{{
              t('dashboard.maps.baseline.use')
            }}</span>
            <span v-else class="w-12 shrink-0"></span>
          </button>
        </li>
      </ul>
    </div>
  </div>
</template>
