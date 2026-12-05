<script setup>
import { computed, ref, shallowRef, useId } from 'vue';
import { useBackdrop, useDialog } from '../dashboard/dialog.js';
import { actionButton, chip } from '../dashboard/ui.js';
import { date } from '../format.js';
import { t } from '../i18n/index.js';

defineProps({
  records: { type: Array, required: true },
  showTime: Boolean,
  overlay: Boolean,
});
const emit = defineEmits(['visibility']);
const api = window.truediv;
const dialog = ref(null);
const preview = shallowRef(null);
const busy = ref(false);
const error = ref('');
const refreshed = ref(false);
const title = useId();
const warning = useId();
let id = null;
let request = 0;
let opener;
let backdrop;
const cancel = () => {
  if (!busy.value) close();
};
const { activate, deactivate } = useDialog(dialog, { close: cancel, returnTo: () => opener, manual: true });

const labels = computed(() => ({
  version: t('readingReport.version'),
  language: t('readingReport.language'),
  resolution: t('readingReport.resolution'),
  map: t('readingReport.map'),
  items: t('readingReport.items'),
  flags: t('readingReport.flags'),
}));

function returnTime(record) {
  return date(Number.parseInt(record.slice(36, 52), 16) / 1000, { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function open(record, event) {
  if (id !== null) return;
  id = record;
  refreshed.value = false;
  opener = event.currentTarget;
  backdrop = useBackdrop(cancel);
  dialog.value.showModal();
  activate();
  emit('visibility', true);
  return loadPreview(record);
}

async function loadPreview(record) {
  const current = ++request;
  preview.value = null;
  error.value = '';
  try {
    const data = await api.readingReportPreview(record);
    if (current !== request) return;
    if (data) preview.value = data;
    else error.value = 'preview';
  } catch {
    if (current === request) error.value = 'preview';
  }
}

function close() {
  if (!dialog.value?.open) return;
  dialog.value.close();
  deactivate();
  request++;
  id = null;
  preview.value = null;
  emit('visibility', false);
}

async function confirm() {
  if (busy.value || !preview.value || id === null) return;
  busy.value = true;
  error.value = '';
  refreshed.value = false;
  try {
    const result = await api.readingReportConfirm(id);
    if (result === true) close();
    else if (result === 'stale') {
      await loadPreview(id);
      refreshed.value = !!preview.value;
    } else error.value = 'confirm';
  } catch {
    error.value = 'confirm';
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div v-if="records.length" class="py-0.5">
    <ul class="flex flex-col items-start gap-1">
      <li v-for="record in records" :key="record" class="flex flex-wrap items-center gap-x-2">
        <span v-if="showTime" class="text-slate-400">{{ t('readingReport.returnTime', { time: returnTime(record) }) }}</span>
        <button type="button" :class="[chip, overlay ? 'min-h-6 py-0.5 text-[1em]' : 'h-7 text-[11px]']" @click="open(record, $event)">
          {{ t('readingReport.action') }}
        </button>
      </li>
    </ul>
    <dialog
      ref="dialog"
      class="fixed inset-0 m-0 h-full max-h-none w-full max-w-none items-center justify-center overflow-hidden bg-transparent p-2 text-slate-100 backdrop:bg-black/55 open:flex"
      :aria-labelledby="title"
      :aria-describedby="warning"
      aria-modal="true"
      @cancel.prevent="cancel"
      @mousedown="backdrop?.mousedown($event)"
      @mouseup="backdrop?.mouseup($event)"
      @click="backdrop?.click($event)"
    >
      <section
        class="flex max-h-full w-full max-w-[34rem] flex-col overflow-hidden rounded-xl bg-ink p-5 ring-1 ring-white/10 shadow-2xl"
        :class="overlay ? 'text-[max(13px,1em)]' : 'text-[13px]'"
      >
        <header class="mb-3 shrink-0">
          <h2 :id="title" class="reading-report-title mb-2 font-semibold">
            {{ t('readingReport.action') }}
          </h2>
          <p :id="warning" class="text-slate-300">
            {{ t('readingReport.publicWarning') }} <strong class="text-amber-200 font-medium">{{ t('readingReport.publicNotice') }}</strong>
          </p>
        </header>
        <div
          class="min-h-0 overflow-y-auto p-1 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-gold"
          :tabindex="preview ? 0 : undefined"
          :aria-label="preview ? t('readingReport.preview') : undefined"
          :role="preview ? 'region' : undefined"
        >
          <div v-if="preview">
            <img :src="preview.image" :alt="t('readingReport.grid')" class="mb-3 w-full rounded-md ring-1 ring-white/10" />
            <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
              <template v-for="(label, key) in labels" :key="key">
                <dt class="text-slate-300">{{ label }}</dt>
                <dd class="break-words">{{ preview.fields[key] }}</dd>
              </template>
            </dl>
            <p class="mt-3">{{ preview.fields.attachment }}</p>
          </div>
          <p v-else-if="!error" role="status">{{ t('readingReport.loading') }}</p>
        </div>
        <p v-if="error" class="mt-2 shrink-0 text-rose-300" role="alert">
          {{ error === 'preview' ? t('readingReport.previewError') : t('readingReport.openError') }}
        </p>
        <p v-if="refreshed" class="mt-2 shrink-0 text-slate-300" role="status">{{ t('readingReport.previewRefreshed') }}</p>
        <footer class="reading-report-footer mt-2 flex shrink-0 flex-wrap justify-end gap-2 pt-3">
          <button type="button" data-autofocus autofocus :class="[actionButton, 'h-8 disabled:opacity-50']" :disabled="busy" @click="cancel">
            {{ t('readingReport.cancel') }}
          </button>
          <button
            type="button"
            class="h-8 rounded-md bg-gold/90 px-3 font-medium text-ink hover:bg-gold disabled:opacity-50"
            :disabled="busy || !preview"
            @click="confirm"
          >
            {{ t('readingReport.confirm') }}
          </button>
        </footer>
      </section>
    </dialog>
  </div>
</template>

<style scoped>
.reading-report-title {
  font-size: 15px;
}

.reading-report-footer {
  border-top: 1px solid rgb(255 255 255 / 10%);
}
</style>
