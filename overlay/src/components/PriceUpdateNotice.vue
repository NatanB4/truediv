<script setup>
import { t } from '../i18n/index.js';

import { computed } from 'vue';
import { quoteTime } from '../format.js';

const props = defineProps({ live: { type: Object, required: true } });

const notices = computed(() => {
  const { prices, price_source: source, league, location } = props.live;
  if (!prices?.updates) return [];
  if (prices.enabled && !prices.ninja_at && !prices.community_at && league?.id === null && league.list === 'unavailable') {
    return [t('overlay.prices.savedPricesLeagueListUnavailable')];
  }

  const sources = source === 'community' ? ['ninja', 'community'] : ['ninja'];
  const updates = sources.flatMap((key) => {
    const status = prices.updates[key];
    if (!status && !prices.refreshing) return [];
    const at = prices[`${key}_at`];
    const label = sources.length === 1 ? '' : key === 'ninja' ? 'poe.ninja · ' : t('overlay.prices.community');
    if (status === 'loading') return [t('overlay.prices.fetchingPrices', { label })];
    const categories = key === 'ninja' ? (prices.categories ?? []) : [];
    const oldest = categories.reduce((date, row) => (Date.parse(row.fetched_at) < Date.parse(date) ? row.fetched_at : date), at);
    const stamp = Number.isFinite(Date.parse(oldest)) ? quoteTime(oldest) : '';
    const period = oldest === at ? t('overlay.prices.at') : t('overlay.prices.since');
    const saved = at && stamp ? t('overlay.prices.prices', { period, stamp }) : at ? t('overlay.prices.savedPricesDate') : t('overlay.prices.savedPrices');
    if (status === 'awaiting_snapshot' && !prices.refreshing) {
      const waiting = t('overlay.prices.awaitingSnapshot');
      return [at ? `${waiting} · ${label}${saved}` : waiting];
    }
    if (status === 'pending') {
      const waiting = location === 'map' || location === 'loading' ? t('overlay.prices.applyAfterLeavingMap') : t('overlay.prices.waitingApply');
      return [`${label}${at ? t('overlay.prices.newPrices', { saved }) : t('overlay.prices.pricesDownloaded')} ${waiting}`];
    }
    if (status === 'disabled') return [t('overlay.prices.updatesOff', { label, saved })];
    if (status === 'failed' && !prices.refreshing) return [t('overlay.prices.updateUnavailable', { label, saved })];
    if (prices.refreshing && !at) return [t('overlay.prices.fetchingPrices', { label })];
    if (status === 'failed') return [t('overlay.prices.tryingUpdate', { label, saved })];
    return [];
  });
  return prices.pending_categories?.length ? [t('overlay.prices.partialSnapshot'), ...updates] : updates;
});
</script>

<template>
  <div v-if="notices.length" role="status" class="rounded-md border border-amber-400/25 bg-[#18181c]/90 text-amber-200 leading-snug">
    <p v-for="notice in notices" :key="notice">{{ notice }}</p>
  </div>
</template>
