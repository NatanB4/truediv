<script setup>
import { t } from '../i18n/index.js';

// Settings › Capture: the current Client.txt and "Change" (system file picker. The main process
// validates the name and restarts the engine using the new file).
import { computed, ref } from 'vue';
import { clientLogState, useClientLog } from '../clientLog.js';

const { status, busy, choose } = useClientLog();
const state = computed(() => clientLogState(status.value));
const note = ref('');

async function change() {
  if (busy.value) return;
  note.value = '';
  const result = await choose();
  if (result.message) note.value = result.message;
}
</script>

<template>
  <section class="flex flex-col gap-2">
    <span class="label">{{ t('dashboard.clientLogSection.gameClientTxt') }}</span>
    <p class="text-[12px] text-slate-300">{{ t('dashboard.clientLogSection.truedivReadsFileTellEnterLeave') }}</p>
    <div class="flex items-center gap-2 min-w-0">
      <span class="flex-1 min-w-0 text-[12px] text-slate-100 break-all">{{ status?.path || '—' }}</span>
      <button
        class="shrink-0 px-3 h-8 rounded-md bg-white/[0.06] hover:bg-white/10 text-slate-100 text-[12px] aria-disabled:opacity-50"
        :aria-disabled="Boolean(busy)"
        :aria-label="t('dashboard.clientLogSection.changeClientTxt')"
        @click="change"
      >
        {{ t('dashboard.clientLogSection.change') }}
      </button>
    </div>
    <p :class="['text-[12px]', state.ok === false ? 'text-amber-200' : 'text-slate-400']">{{ state.text }}</p>
    <p :class="note ? 'text-[12px] text-slate-300' : 'sr-only'" role="status">{{ note }}</p>
  </section>
</template>
