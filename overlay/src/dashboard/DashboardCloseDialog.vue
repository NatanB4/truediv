<script setup>
import { t } from '../i18n/index.js';

import { onBeforeUnmount, onMounted, ref, useId } from 'vue';
import { useBackdrop } from './dialog.js';

const emit = defineEmits(['shown', 'choose']);
const panel = ref(null);
const title = useId();
const description = useId();
const cancel = () => emit('choose', 'cancel');
const backdrop = useBackdrop(cancel);
onMounted(() => {
  panel.value.showModal();
  emit('shown');
});
onBeforeUnmount(() => panel.value.close());
</script>

<template>
  <dialog
    ref="panel"
    :aria-labelledby="title"
    :aria-describedby="description"
    aria-modal="true"
    class="fixed inset-0 m-0 h-full w-full max-h-none max-w-none bg-transparent p-6 text-slate-200 open:flex items-center justify-center backdrop:bg-black/55"
    @cancel.prevent="cancel"
    @keydown.esc.stop
    @mousedown="backdrop.mousedown"
    @mouseup="backdrop.mouseup"
    @click="backdrop.click"
  >
    <section class="w-[420px] max-w-full rounded-xl bg-ink p-5 text-[13px] ring-1 ring-white/10 shadow-2xl">
      <h2 :id="title" class="text-[15px] font-semibold text-slate-100">{{ t('electron.dashboardClose.question') }}</h2>
      <p :id="description" class="mt-2 text-slate-300">
        {{ t('dashboard.dashboardCloseDialog.closingExitsTruedivMinimizingSendsDashboard') }}
      </p>
      <footer class="mt-5 flex justify-end gap-2">
        <button type="button" class="h-8 rounded-md px-3 text-rose-200 ring-1 ring-rose-400/25 hover:bg-rose-500/15" @click="emit('choose', 'quit')">
          {{ t('dashboard.dashboardCloseDialog.close') }}
        </button>
        <button type="button" autofocus class="h-8 rounded-md bg-gold/90 px-3 font-medium text-ink hover:bg-gold" @click="emit('choose', 'minimize')">
          {{ t('dashboard.dashboardCloseDialog.minimize') }}
        </button>
      </footer>
    </section>
  </dialog>
</template>
