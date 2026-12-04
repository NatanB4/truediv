<script setup>
import { t } from '../i18n/index.js';

// Full-width league notices (W7): unconfirmed current league (asks for confirmation, with the
// button to resolve it), league that was removed from the server list (asks for another), and session with maps from more than
// one league (totals combine economies).
import { computed } from 'vue';
import { ExclamationTriangleIcon } from '@heroicons/vue/16/solid';
import { leagueWarnings } from '../league.js';

const props = defineProps({
  league: { type: Object, default: null },
  // "Start new session" already requested: wait for the engine response.
  sessionBusy: Boolean,
});
const emit = defineEmits(['confirm', 'open', 'new-session']);
const warnings = computed(() => leagueWarnings(props.league));
const button = 'shrink-0 h-7 px-3 rounded-md text-[12px] font-medium';
</script>

<template>
  <div v-if="warnings.length" class="shrink-0 flex flex-col">
    <div
      v-for="warning in warnings"
      :key="warning.kind"
      role="status"
      class="flex items-center gap-3 px-4 py-2 bg-amber-500/10 border-b border-amber-400/20 text-[12px] text-amber-100"
    >
      <ExclamationTriangleIcon class="w-4 h-4 shrink-0 text-amber-300" aria-hidden="true" />
      <span class="min-w-0 flex-1">{{ warning.text }}</span>
      <template v-if="warning.kind === 'unconfirmed'">
        <button :class="[button, 'bg-gold/90 text-ink hover:bg-gold']" @click="emit('confirm')">{{ warning.action }}</button>
        <button :class="[button, 'bg-white/[0.08] text-amber-50 hover:bg-white/15']" @click="emit('open')">{{ warning.other }}</button>
      </template>
      <button
        v-else-if="warning.kind === 'missing' || warning.kind === 'unlisted'"
        :class="[button, 'bg-gold/90 text-ink hover:bg-gold']"
        @click="emit('open')"
      >
        {{ warning.action }}
      </button>
      <button
        v-else-if="warning.kind === 'mixed'"
        :class="[button, 'bg-white/[0.08] text-amber-50 hover:bg-white/15 disabled:opacity-50']"
        :disabled="sessionBusy"
        @click="emit('new-session')"
      >
        {{ t('dashboard.leagueBanner.startNewSession') }}
      </button>
    </div>
  </div>
</template>
