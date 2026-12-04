<script setup>
import { t } from '../../i18n/index.js';

import { onBeforeUnmount, useId, watch } from 'vue';
import SessionsPanel from '../SessionsPanel.vue';
import { createPending } from '../clickGuard.js';
import SettingSwitch from './SettingSwitch.vue';

const props = defineProps({
  pauseHideout: Boolean,
  sessions: { type: Array, default: () => [] },
  activeSession: { type: Number, default: null },
  sessionBusy: Boolean,
  openMode: { type: String, default: 'ask' },
  openRecent: { type: Number, default: 30 },
  forgetPreview: { type: Object, default: null },
  deleteError: { type: Number, default: 0 },
  focusedSettingId: { type: String, default: null },
});

const emit = defineEmits(['pause-hideout', 'new-session', 'session', 'delete-session', 'confirm-delete', 'cancel-delete']);

// M6 (QA de abuso da interface): o interruptor só muda com a resposta do motor; cliques seguidos até lá não repetem o pedido.
const pauseLock = createPending({ timeoutMs: 3000 });
function togglePause() {
  if (pauseLock.start()) emit('pause-hideout', !props.pauseHideout);
}
watch(
  () => props.pauseHideout,
  () => pauseLock.done(),
);
onBeforeUnmount(() => pauseLock.done());

const pauseId = useId();
const pauseHelpId = useId();
const focusRing = (id) => (props.focusedSettingId === id ? '!ring-2 !ring-white transition-shadow' : '');
</script>

<template>
  <section
    data-setting-id="sessions-pause"
    tabindex="-1"
    :class="['surface-l1 rounded-2xl p-4 flex items-center justify-between gap-4 focus:outline-none', focusRing('sessions-pause')]"
  >
    <div>
      <div :id="pauseId" class="text-xs font-medium text-[#f4f4f5]">{{ t('settings.sessionsSection.pauseTimeHideout') }}</div>
      <div :id="pauseHelpId" class="text-[11px] text-[#a1a1aa]">
        {{ t('settings.sessionsSection.idleTimeHideoutStopsCountingTowards') }}
      </div>
    </div>
    <SettingSwitch :checked="pauseHideout" :labelled-by="pauseId" :described-by="pauseHelpId" @toggle="togglePause" />
  </section>
  <div class="divider-h"></div>
  <div data-setting-id="sessions-list" tabindex="-1" :class="['surface-l1 rounded-2xl p-4 focus:outline-none', focusRing('sessions-list')]">
    <SessionsPanel
      :sessions="sessions"
      :active="activeSession"
      :starting="sessionBusy"
      :open-mode="openMode"
      :open-recent="openRecent"
      :forget-preview="forgetPreview"
      :delete-error="deleteError"
      @new-session="emit('new-session')"
      @session="(cmd, extra) => emit('session', cmd, extra)"
      @delete-session="(session) => emit('delete-session', session)"
      @confirm-delete="(id) => emit('confirm-delete', id)"
      @cancel-delete="emit('cancel-delete')"
    />
  </div>
</template>
