<script setup>
import { t } from '../i18n/index.js';

import { XMarkIcon } from '@heroicons/vue/24/outline';
import { pill } from '../dashboard/ui.js';
import OverlayControls from './OverlayControls.vue';

// Folha inferior: cabeçalho, número e sessão continuam visíveis por cima, como prévia ao vivo.
// Só o visual do overlay; fonte de preço, cotações, dica e sessão ficam na dashboard.
const settings = defineModel({ type: Object, required: true });
defineProps({ mode: { type: String, default: 'extended' }, sessionId: { type: Number, default: null } });
defineEmits(['close', 'dashboard', 'mode', 'corner']);
</script>

<template>
  <div
    class="absolute inset-x-0 bottom-0 z-[60] max-h-[60%] flex flex-col rounded-t-xl bg-ink ring-1 ring-white/15 shadow-[0_-8px_24px_rgba(0,0,0,0.5)] text-slate-200 text-[13px] interactive"
    data-interactive="true"
    role="dialog"
    :aria-label="t('overlay.settings.overlaySettings')"
  >
    <div class="flex items-center justify-between h-9 pl-3 pr-1.5 border-b border-white/[0.08] shrink-0">
      <span class="text-[13px] font-semibold text-slate-100">{{ t('settings.title') }}</span>
      <button
        class="w-6 h-6 rounded-md flex items-center justify-center text-slate-300 hover:bg-white/10 hover:text-white"
        :title="t('overlay.settings.closeSettings')"
        :aria-label="t('overlay.settings.closeSettings')"
        @click="$emit('close')"
      >
        <XMarkIcon class="w-4 h-4" />
      </button>
    </div>
    <div class="flex-1 overflow-y-auto px-3 py-2.5 flex flex-col gap-3">
      <OverlayControls v-model="settings" :mode="mode" :session-id="sessionId" @mode="$emit('mode', $event)" @corner="$emit('corner', $event)" />
      <div class="flex flex-col gap-1.5 pt-2 border-t border-white/[0.08]">
        <span class="text-[12px] text-slate-300">{{ t('overlay.settings.priceSourceQuotesLootTipSessions') }}</span>
        <button :class="[pill(false), 'self-start']" @click="$emit('dashboard')">{{ t('overlay.settings.openDashboard') }}</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.accent-gold {
  accent-color: var(--color-gold, #ffffff);
}
</style>
