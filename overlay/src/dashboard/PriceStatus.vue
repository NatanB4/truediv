<script setup>
import { engineMessageText } from '../engineTexts.js';
import { t } from '../i18n/index.js';

import { computed } from 'vue';
import { ArrowPathIcon } from '@heroicons/vue/16/solid';
import { quoteTime } from '../format.js';

const props = defineProps({
  prices: { type: Object, default: null },
  result: { type: Object, default: null },
});
defineEmits(['refresh']);

const rows = computed(() => [
  { label: 'poe.ninja', at: props.prices?.ninja_at, cached: props.prices?.ninja_cached },
  { label: t('dashboard.priceStatus.community'), at: props.prices?.community_at, cached: props.prices?.community_cached },
]);
// Date by category (W7): the overall date is the newest category's date and would hide a stale one.
const OLD_MS = 24 * 3600 * 1000;
const categories = computed(() => {
  const now = Date.now();
  return (props.prices?.categories || []).map((row) => ({ ...row, old: !(now - Date.parse(row.fetched_at) < OLD_MS) }));
});
const oldCount = computed(() => categories.value.filter((row) => row.old).length);
const wait = computed(() => props.prices?.refresh_wait || 0);
const busy = computed(() => Boolean(props.prices?.refreshing));
// With no engine state yet, the button stays available: the request is sent and the engine responds.
const updatesOff = computed(() => props.prices != null && !props.prices.enabled);
const disabled = computed(() => busy.value || wait.value > 0 || updatesOff.value);
const hasQuotes = computed(() => Boolean(props.prices?.ninja_at || props.prices?.community_at));
const label = computed(() => {
  if (busy.value) return t('dashboard.priceStatus.updating');
  return wait.value > 0 ? t('dashboard.priceStatus.updatePricesS', { wait: wait.value }) : t('dashboard.priceStatus.updatePrices');
});
const tone = computed(
  () =>
    ({
      updated: 'text-emerald-300/90',
      unchanged: 'text-slate-300',
      failed: 'text-amber-300/90',
      cooldown: 'text-slate-300',
      error: 'text-amber-300/90',
    })[props.result?.status] || 'text-slate-300',
);
</script>

<template>
  <section class="flex flex-col gap-2">
    <span class="label">{{ t('dashboard.priceStatus.prices') }}</span>
    <span v-if="!hasQuotes" class="text-[12px] text-slate-300">{{ t('dashboard.priceStatus.pricesShowTheyComeServerLeague') }}</span>
    <dl v-else class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 text-[12px] tabular-nums">
      <dt class="text-slate-300">{{ t('dashboard.leagueTabs.league') }}</dt>
      <dd class="truncate text-slate-200" :title="prices?.league || ''">
        {{ prices?.league || '—' }}<span v-if="prices?.loaded === false" class="text-amber-200"> {{ t('dashboard.priceStatus.poeNinjaPrices') }}</span>
      </dd>
      <template v-for="row in rows" :key="row.label">
        <dt class="text-slate-300">{{ row.label }}</dt>
        <dd class="text-slate-200">
          {{ quoteTime(row.at) }}<span v-if="row.at && row.cached" class="text-slate-300"> {{ t('dashboard.priceStatus.cache') }}</span>
        </dd>
      </template>
    </dl>
    <details v-if="categories.length" class="text-[12px] text-slate-300">
      <summary class="cursor-pointer select-none hover:text-slate-200">
        {{ t('dashboard.priceStatus.dateCategory')
        }}<span v-if="oldCount" class="text-amber-200"> {{ t('dashboard.priceStatus.pricesMoreThanDayOld', { oldCount }) }}</span>
      </summary>
      <dl class="mt-2 grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-1 tabular-nums">
        <template v-for="row in categories" :key="row.category">
          <dt class="truncate">{{ row.label }}</dt>
          <dd :class="row.old ? 'text-amber-200' : 'text-slate-200'">{{ quoteTime(row.fetched_at) }}</dd>
        </template>
      </dl>
    </details>
    <button
      class="self-start h-8 inline-flex items-center gap-2 pl-3 pr-3 rounded-md text-[12px] bg-white/[0.06] text-slate-200 hover:bg-white/10 disabled:opacity-50 disabled:hover:bg-white/[0.06] disabled:cursor-default tabular-nums transition-colors"
      :disabled="disabled"
      @click="$emit('refresh')"
    >
      <ArrowPathIcon :class="['w-3.5 h-3.5', busy && 'animate-spin']" />
      {{ label }}
    </button>
    <span v-if="updatesOff" class="text-[12px] text-slate-300">{{ t('dashboard.priceStatus.updatesOff') }}</span>
    <span v-if="result && result.status !== 'running'" :class="['text-[11px]', tone]">{{ engineMessageText(result) }}</span>
    <span v-else-if="hasQuotes && !updatesOff" class="text-[12px] text-slate-300">{{ t('dashboard.priceStatus.downloadsBothSetsPricesNowPrices') }}</span>
  </section>
</template>
