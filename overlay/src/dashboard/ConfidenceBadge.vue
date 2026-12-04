<script setup>
import { t } from '../i18n/index.js';

import { computed, inject } from 'vue';
import { CheckCircleIcon, ExclamationTriangleIcon, QuestionMarkCircleIcon } from '@heroicons/vue/16/solid';
import { confidenceTitle, shownFirmPercent } from '../confidence.js';
import { SHOW_UNREADABLE, unreadableLabel } from './unreadableRuns.js';

// Profit confidence badge for multiple maps (period or session): how much of the value has
// reliable readings and prices, and how many maps need review.
const props = defineProps({
  confidence: { type: Object, default: null },
  scope: { type: Object, default: undefined },
});
const showUnreadable = inject(SHOW_UNREADABLE, null);
const unreadable = computed(() => props.confidence?.reasons?.some(({ code, count }) => code === 'unreadable' && count > 0));
const STYLES = {
  firm: { icon: CheckCircleIcon, cls: 'text-emerald-300 bg-emerald-400/10 ring-emerald-400/20' },
  approx: { icon: ExclamationTriangleIcon, cls: 'text-amber-200 bg-amber-400/10 ring-amber-400/25' },
  unknown: { icon: QuestionMarkCircleIcon, cls: 'text-amber-300 bg-amber-400/15 ring-amber-400/35' },
};
const style = computed(() => STYLES[props.confidence?.level] || null);
const toCheck = computed(() => (props.confidence?.maps ? props.confidence.maps.approx + props.confidence.maps.unknown : 0));
const share = computed(() => shownFirmPercent(props.confidence));
const text = computed(() => {
  if (props.confidence.level === 'firm') return t('dashboard.confidenceBadge.confirmedProfit');
  const parts = [
    share.value == null ? null : t('dashboard.confidenceBadge.confirmedPercent', { share: share.value }),
    toCheck.value
      ? t('dashboard.confidenceBadge.reviewMaps', { toCheck: toCheck.value, value2: toCheck.value === 1 ? t('common.map') : t('common.maps') })
      : null,
  ];
  return parts.filter(Boolean).join(' · ') || (props.confidence.level === 'unknown' ? t('dashboard.confidenceBadge.incompleteProfit') : '');
});
const title = computed(() => {
  const base = confidenceTitle(props.confidence);
  return toCheck.value ? t('dashboard.confidenceBadge.openMapMarkedReview', { base }) : base;
});
</script>

<template>
  <span v-if="style" class="inline-flex min-w-0 flex-wrap items-center gap-2">
    <span
      :class="['inline-flex items-center gap-1 h-5 px-2 rounded-md ring-1 text-[11px] font-medium whitespace-nowrap min-w-0 overflow-hidden', style.cls]"
      :title="title"
      role="status"
      :aria-label="title"
    >
      <component :is="style.icon" class="w-3.5 h-3.5 shrink-0" aria-hidden="true" /><span class="truncate">{{ text }}</span>
    </span>
    <button
      v-if="unreadable && showUnreadable"
      type="button"
      class="text-left text-xs text-amber-200 underline underline-offset-2 hover:text-amber-100 focus-visible:outline-gold"
      @click="showUnreadable(scope)"
    >
      {{ unreadableLabel() }}
    </button>
  </span>
</template>
