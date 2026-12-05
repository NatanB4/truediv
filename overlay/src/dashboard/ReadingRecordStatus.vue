<script setup>
import { t } from '../i18n/index.js';

defineProps({ live: { type: Object, required: true } });
const chip =
  'flex min-w-0 max-w-[240px] items-center gap-2 pl-2 pr-3 py-1 whitespace-nowrap rounded-full bg-white/[0.05] ring-1 ring-white/10 text-[11px] text-slate-300';
const dot = 'w-1.5 h-1.5 shrink-0 rounded-full';
</script>

<template>
  <div v-if="live.developer_records || live.developer_records_refused || live.reading_previews_pending > 0" class="flex min-w-0 flex-wrap items-center gap-2">
    <span v-if="live.developer_records" :class="chip" :title="t('readingReport.developerBadge')">
      <span :class="[dot, 'bg-rose-400']" aria-hidden="true"></span>
      <span class="truncate">{{ t('readingReport.developerBadge') }}</span>
    </span>
    <span v-else-if="live.developer_records_refused" :class="chip" role="status" :title="t('readingReport.developerRefused')">
      <span :class="[dot, 'bg-rose-400']" aria-hidden="true"></span>
      <span class="truncate">{{ t('readingReport.developerRefused') }}</span>
    </span>
    <span
      v-if="live.reading_previews_pending > 0"
      :class="chip"
      role="status"
      :title="[t('readingReport.pendingDeletion', { count: live.reading_previews_pending }), t('readingReport.retryDeletion')].join(' ')"
    >
      <span :class="[dot, 'bg-amber-400']" aria-hidden="true"></span>
      <span class="truncate">{{ t('readingReport.pendingDeletion', { count: live.reading_previews_pending }) }}</span>
    </span>
  </div>
</template>
