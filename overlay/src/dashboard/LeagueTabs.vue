<script setup>
import { isSingular, t } from '../i18n/index.js';

// League for statistics and drops (W7): medians and comparisons never combine leagues. By default
// the current league is shown. Other leagues with maps (and old maps without a recorded league) are
// one click away. It only filters the view and does not change the current league.
import { computed } from 'vue';
import { leagueTabs } from '../league.js';
import { leftOutShort, leftOutText } from './stats.js';

const props = defineProps({
  // stats.leagues ([{ league, runs }]), stats.league (the one shown), and the current league ID.
  buckets: { type: Array, default: () => [] },
  shown: { type: String, default: null },
  inUse: { type: String, default: null },
});
const emit = defineEmits(['select']);
const tabs = computed(() => leagueTabs(props.buckets, props.shown, props.inUse));
const maps = (count) => `${count} ${isSingular(count) ? t('common.map') : t('common.maps')}`;
</script>

<template>
  <div v-if="tabs.length" class="shrink-0 flex items-center gap-2 min-w-0 text-[12px]" role="group" :aria-label="t('dashboard.leagueTabs.statisticsLeague')">
    <span class="label shrink-0">{{ t('dashboard.leagueTabs.league') }}</span>
    <div class="flex items-center gap-1 min-w-0 overflow-x-auto">
      <button
        v-for="tab in tabs"
        :key="tab.key"
        type="button"
        :aria-pressed="tab.active"
        :class="[
          'h-7 px-3 whitespace-nowrap rounded-md transition-colors',
          tab.active ? 'bg-white/10 text-slate-100' : 'bg-white/[0.03] text-slate-300 hover:bg-white/[0.08]',
        ]"
        :title="
          [tab.current ? t('dashboard.leagueTabs.currentLeague') : t('dashboard.leagueTabs.viewDoesChangeCurrentLeague'), leftOutText(tab)]
            .filter(Boolean)
            .join('\n')
        "
        @click="emit('select', tab.key)"
      >
        {{ tab.label }}<span v-if="tab.current" class="ml-1 text-slate-400">{{ t('dashboard.leagueTabs.use') }}</span>
        <span class="ml-1 font-mono text-slate-400">{{ maps(tab.runs) + leftOutShort(tab) }}</span>
      </button>
    </div>
    <span class="shrink-0 text-slate-400 max-[1099px]:hidden">{{ t('dashboard.leagueTabs.eachLeagueSeparateEconomyStatisticsNever') }}</span>
  </div>
</template>
