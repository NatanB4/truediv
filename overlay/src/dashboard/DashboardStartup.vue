<script setup>
import { t } from '../i18n/index.js';
import { LABELS, problemText } from '../engineTexts.js';
import StartupCheck from './StartupCheck.vue';
import DatabaseRecovery from './DatabaseRecovery.vue';

defineProps(['engine', 'live', 'restarting', 'leagueInBanner']);
defineEmits(['retry', 'open-settings', 'refresh-prices', 'blocking', 'log-blocking']);
</script>

<template>
  <div v-if="engine.status.value.recovery" class="px-3 py-2 rounded-lg bg-amber-500/15 text-amber-100">
    <DatabaseRecovery />
  </div>
  <p
    v-else-if="engine.problem.value"
    role="alert"
    class="px-3 py-2 rounded-lg bg-amber-500/15 text-amber-100 text-[12px] whitespace-pre-line break-words select-text"
  >
    <strong class="font-semibold">{{ engine.problem.value.title }}.</strong>
    {{ problemText(engine.problem.value, engine.status.value) }}
    <template v-if="engine.problem.value.kind === 'stopped' && engine.restartIn.value">
      {{ t('dashboard.retryingS', { restartIn: engine.restartIn.value }) }}</template
    >
    <button
      v-if="engine.restartAvailable?.value || (engine.problem.value.kind === 'stopped' && engine.gaveUp.value)"
      type="button"
      class="ml-2 h-7 px-3 rounded-md bg-amber-300/20 text-amber-50 font-medium hover:bg-amber-300/30 aria-disabled:opacity-50"
      :aria-disabled="restarting"
      @click="!restarting && $emit('retry')"
    >
      {{ restarting ? LABELS.retrying : engine.restartAvailable?.value ? t('dashboard.recovery.restartEngine') : LABELS.retry }}
    </button>
  </p>
  <div v-if="engine.restoreInterrupted?.value" class="flex items-center gap-2 px-3 py-2 rounded-lg bg-amber-500/15 text-amber-100 text-[12px]">
    <p role="status">{{ t('dashboard.recovery.interrupted') }}</p>
    <button type="button" class="ml-auto px-2 py-1 rounded-md hover:bg-amber-300/20" @click="engine.dismissRestoreInterrupted">
      {{ t('dashboard.noticesButton.dismiss') }}
    </button>
  </div>
  <StartupCheck
    :live="live"
    :league-in-banner="leagueInBanner"
    @open-settings="$emit('open-settings', $event)"
    @refresh-prices="$emit('refresh-prices')"
    @blocking="$emit('blocking', $event)"
    @log-blocking="$emit('log-blocking', $event)"
  />
</template>
