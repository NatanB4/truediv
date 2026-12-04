<script setup>
import { t } from '../i18n/index.js';

import { computed } from 'vue';
import { div } from '../format.js';
import CostBadge from './CostBadge.vue';
import { sourceText, useText } from '../costs.js';

// Map cost: locked profile, what disappeared from inventory (suggestion), or nothing.
const props = defineProps({
  run: { type: Object, required: true },
  profiles: { type: Array, default: () => [] },
});
const emit = defineEmits(['set']);

const SOURCES = {
  get profile() {
    return t('dashboard.maps.stats.strategy');
  },
  get suggestion() {
    return t('dashboard.runCost.whatDisappearedInventory');
  },
  get custom() {
    return t('dashboard.runCost.cost');
  },
};
const consumedTotal = computed(() => (props.run.consumed || []).reduce((sum, item) => sum + item.total, 0));
const set = (source, extra = {}) => emit('set', { started_at: props.run.started_at, seed: props.run.seed, source, ...extra });
const chip = 'h-7 px-3 rounded-md ring-1 ring-white/10 text-[11px] text-slate-300 hover:bg-white/[0.06] transition-colors';
</script>

<template>
  <section class="rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02]">
    <header class="flex items-center justify-between pl-4 pr-4 h-10 border-b border-white/[0.06]">
      <div class="flex items-baseline gap-2 min-w-0">
        <h2 class="text-[13px] font-semibold text-slate-100 whitespace-nowrap">{{ t('dashboard.runCost.mapCost') }}</h2>
        <span class="text-[11px] text-slate-300 truncate">
          {{ run.cost ? `${SOURCES[run.cost.source]}${run.cost.profile ? ` · ${run.cost.profile}` : ''}` : t('dashboard.runCost.activeStrategyEntry') }}
        </span>
      </div>
      <span class="font-mono text-[13px] text-rose-300 whitespace-nowrap">{{ t('dashboard.runCost.div', { value1: div(run.cost_divine) }) }}</span>
    </header>
    <div class="px-4 py-3 flex flex-col gap-3">
      <div v-if="run.cost?.lines.length" class="flex flex-wrap gap-x-3 gap-y-1">
        <span v-for="line in run.cost.lines" :key="line.label" class="flex items-center gap-1 text-[11px] text-slate-300">
          <img v-if="line.icon" :src="line.icon" alt="" class="w-4 h-4 object-contain" />
          {{ line.label }}
          <span v-if="line.unpriced" class="font-mono text-amber-200" :title="t('dashboard.runCost.priceMapEntryExcludedCostDoes')">{{
            t('dashboard.runCost.unpriced', { quantity: line.quantity })
          }}</span>
          <span v-else class="font-mono text-slate-300">×{{ line.quantity }} = {{ div(line.total) }}</span>
          <span v-if="sourceText(line) || useText(line)" class="text-slate-400"> ({{ [useText(line), sourceText(line)].filter(Boolean).join(' · ') }}) </span>
        </span>
      </div>
      <div v-if="run.cost_check || run.consumed?.length" class="flex flex-wrap items-center gap-x-3 gap-y-1">
        <CostBadge :check="run.cost_check" labeled />
        <template v-if="run.consumed?.length">
          <span class="text-[11px] text-slate-300">{{ t('dashboard.runCost.disappearedBeforeEntry') }}</span>
          <span v-for="item in run.consumed" :key="item.id" class="flex items-center gap-1 text-[11px] text-slate-300">
            <img v-if="item.icon" :src="item.icon" alt="" class="w-4 h-4 object-contain" />
            {{ item.name }} <span class="font-mono">−{{ item.quantity }}</span>
          </span>
          <span class="text-[11px] text-slate-300">{{ t('dashboard.runCost.includesItemsMovedStash') }}</span>
        </template>
      </div>
      <div class="flex items-center gap-2 flex-wrap">
        <button v-if="run.consumed?.length" :class="[chip, '!ring-gold/40 text-gold']" @click="set('suggestion')">
          {{ t('dashboard.runCost.useWhatDisappearedDiv', { value1: div(consumedTotal) }) }}
        </button>
        <button v-for="profile in profiles" :key="profile.id" :class="chip" @click="set('profile', { profile_id: profile.id })">
          {{ profile.name }} · {{ div(profile.cost) }}
        </button>
        <button :class="chip" @click="set('none')">{{ t('dashboard.runCost.cost') }}</button>
      </div>
    </div>
  </section>
</template>
