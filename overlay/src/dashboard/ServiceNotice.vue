<script setup>
import { XMarkIcon } from '@heroicons/vue/16/solid';
import { t } from '../i18n/index.js';

defineProps({
  text: { type: String, required: true },
  action: { type: String, required: true },
});
const emit = defineEmits(['action', 'dismiss']);
</script>

<template>
  <div class="shrink-0 flex items-center gap-3 px-4 py-2 bg-white/[0.05] border-b border-white/10 text-[12px] text-slate-100">
    <span class="min-w-0 flex-1 break-words" role="status">{{ text }}</span>
    <button class="shrink-0 min-h-7 px-3 rounded-md bg-gold/90 text-ink font-medium hover:bg-gold" type="button" @click="emit('action')">
      {{ action }}
    </button>
    <button
      class="shrink-0 grid place-items-center w-8 h-8 rounded-md hover:bg-white/10"
      type="button"
      :aria-label="t('dashboard.serviceNotice.dismiss')"
      @click="emit('dismiss')"
    >
      <XMarkIcon class="w-4 h-4" aria-hidden="true" />
    </button>
  </div>
</template>
