<script setup>
import { engineMessageText } from '../engineTexts.js';
import { fixed } from '../format.js';

import { isSingular, t } from '../i18n/index.js';

// Settings › Data: local problem report (W4), capture retention and protection (L12, F10).
// Nothing leaves the PC: the report stays where the player saves it, and they decide whether to send it. Captures are never deleted without
// confirmation: the engine responds with what would be removed (`capture_preview`) and only deletes with `confirm: true`.
import { computed, nextTick, onMounted, ref, useId, watch } from 'vue';
import { captureDialog, removedText } from './captureDialog.js';
import { pill } from './ui.js';
import { createClickGuard, createPending } from './clickGuard.js';

const props = defineProps({
  // Engine responses: { usage, preview, bundle } (each null until it arrives).
  info: { type: Object, required: true },
});
const api = window.truediv;
const RETENTION = {
  0: 'dashboard.dataSection.keepEverything',
  7: 'dashboard.dataSection.days',
  14: 'dashboard.dataSection.days2',
  30: 'dashboard.dataSection.days3',
};

const requestUsage = () => api.command('data_usage');
onMounted(requestUsage);
watch([() => props.info.readingRecordsRevision, () => props.info.readingPreviewsPending], requestUsage);
const usage = computed(() => props.info.usage);
const mb = (bytes) => `${fixed(bytes / (1024 * 1024), bytes >= 10 * 1024 * 1024 ? 0 : 1)} MB`;
const kb = (bytes) => (!bytes ? '0 KB' : bytes >= 1024 * 1024 ? mb(bytes) : `${Math.max(1, Math.round(bytes / 1024))} KB`);
// B2 (UI abuse QA): the same unit as in the dialog (the PNG + JSON pair for a return is one capture).
const captureCount = (u) => {
  const n = u.capture_sets ?? u.captures;
  return `${n} ${isSingular(n) ? t('common.capture') : t('common.captures')}`;
};

// The result of the last "Save" only shows until a new preview is requested.
const showBundle = ref(false);
watch(
  () => props.info.bundle,
  () => (showBundle.value = true),
);
function showPreview() {
  showBundle.value = false;
  api.command('support_preview');
}
// Send the request without `confirm`: if anything would be removed, the engine returns a preview and the dialog opens in the row
// (focus on "Cancel"). If nothing would be removed, it just saves. The radio button stays on the saved choice until confirmation.
const protectId = useId();
const protectHelpId = useId();
const bodyId = useId();
const timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
const handled = ref(null);
const dialog = computed(() => (props.info.captures && props.info.captures !== handled.value ? captureDialog(props.info.captures, timeZone) : null));
const cancelButton = ref(null);
// Double-clicking "Delete": a new preview can reopen under the cursor, and the second click would confirm a number
// nobody read. The lock starts when the dialog opens, reopens, or changes, and each blocked click renews it.
const guard = createClickGuard();
let trigger = null;
function request(cmd, extra, event) {
  trigger = event?.currentTarget || null;
  handled.value = props.info.captures; // An old preview does not reopen.
  api.command(cmd, extra);
}
watch(dialog, async (next) => {
  if (!next) return;
  guard.hold();
  await nextTick();
  cancelButton.value?.focus();
});
async function closeDialog() {
  handled.value = props.info.captures;
  await nextTick();
  trigger?.focus();
}
// After deletion: "N captures deleted." when the new usage arrives. If the button that opened it is now
// disabled (no captures left), focus moves to this line. The number is what the engine actually deleted. If it
// returned the preview again (something changed in the meantime), nothing was removed and the dialog reopens with it.
const removed = ref('');
const removedLine = ref(null);
function confirmDialog() {
  const early = guard.blocked();
  guard.hold();
  if (early) return;
  const { cmd, extra } = dialog.value.confirm;
  removed.value = '';
  handled.value = props.info.captures;
  api.command(cmd, extra);
  nextTick(() => trigger?.focus());
}
watch(
  () => props.info.usage,
  async (next) => {
    if (!next?.removed && !next?.removed_previews) return;
    removed.value = [
      next.removed && removedText(next.removed),
      next.removed_previews && t('dashboard.dataSection.previewsRemoved', { count: next.removed_previews }),
    ]
      .filter(Boolean)
      .join(' ');
    await nextTick();
    if (trigger?.disabled) removedLine.value?.focus();
  },
);
const setRetention = (days, event) => request('data_retention_set', { days }, event);
// M6 (UI abuse QA): one request at a time on the toggle. Unlock on response (usage or preview) or after 3 s.
const protectLock = createPending({ timeoutMs: 3000 });
const setProtect = (on, event) => protectLock.start() && request('capture_protect_set', { on }, event);
// Unlock only on this request's response: protection changed in usage or the disable preview arrived.
watch(
  () => props.info.usage?.protected,
  () => protectLock.done(),
);
watch(
  () => props.info.captures,
  (preview) => preview?.action === 'unprotect' && protectLock.done(),
);
const canClear = computed(() => usage.value?.captures > 0 || usage.value?.previews > 0);
const askClear = (event) => canClear.value && request('captures_clear', {}, event);
</script>

<template>
  <section class="flex flex-col gap-4">
    <h3 class="text-[13px] font-semibold text-slate-100">{{ t('dashboard.dataSection.dataSupport') }}</h3>

    <div class="flex flex-col gap-2">
      <span class="label">{{ t('dashboard.dataSection.reportProblem') }}</span>
      <p class="text-[12px] leading-snug text-slate-300">
        {{ t('dashboard.dataSection.createsZipPcInformationHelpsExplain') }}
      </p>
      <div class="flex flex-wrap gap-2">
        <button :class="pill(false)" @click="showPreview">{{ t('dashboard.dataSection.seeWhatIncludedReport') }}</button>
        <button v-if="info.preview" :class="pill(true)" :disabled="info.savingBundle" @click="info.saveBundle()">
          {{ info.savingBundle ? t('dashboard.dataSection.saving') : t('dashboard.dataSection.saveReport') }}
        </button>
      </div>
      <ul
        v-if="info.preview"
        class="flex flex-col gap-1.5 rounded-lg bg-black/25 ring-1 ring-white/[0.08] p-3"
        :aria-label="t('dashboard.dataSection.reportContents')"
      >
        <li v-for="file in info.preview" :key="file.name" class="flex items-baseline gap-2 text-[12px]">
          <span class="font-mono text-slate-100 shrink-0">{{ file.name }}</span>
          <span class="text-slate-300 min-w-0">{{ file.description }}</span>
          <span class="ml-auto font-mono text-slate-300 shrink-0">{{ kb(file.bytes) }}</span>
        </li>
        <li class="pt-1.5 border-t border-white/[0.06] text-[12px] leading-snug text-slate-300">
          {{ t('dashboard.dataSection.excludedDatabaseFullScreenCapturesInstallation') }}
        </li>
      </ul>
      <p :class="info.bundle && showBundle ? ['text-[12px]', info.bundle.ok ? 'text-emerald-300' : 'text-rose-300'] : 'sr-only'" role="status">
        <template v-if="info.bundle && showBundle">{{ engineMessageText(info.bundle) }}</template>
      </p>
    </div>

    <div class="flex flex-col gap-2">
      <span class="label">{{ t('dashboard.dataSection.returnCaptures') }}</span>
      <p class="text-[12px] leading-snug text-slate-300">
        {{ t('dashboard.dataSection.eachTimeReturnMapAppKeeps') }}
        <template v-if="usage">{{
          t('dashboard.dataSection.todayUnreadItemCrops', { value1: captureCount(usage), value2: kb(usage.capture_bytes), crops: usage.crops })
        }}</template>
      </p>
      <p v-if="usage" class="text-[12px] leading-snug text-slate-300">
        {{
          usage.previews === null
            ? t('dashboard.dataSection.previewsUnavailable')
            : t('dashboard.dataSection.previewUsage', {
                previews: t('dashboard.dataSection.previewCount', { count: usage.previews ?? 0 }),
                size: kb(usage.preview_bytes),
              })
        }}
      </p>
      <div class="flex items-start justify-between gap-4">
        <div class="flex flex-col gap-1">
          <span :id="protectId" class="text-[12px] text-slate-100">{{ t('dashboard.dataSection.protectCapturesReaderTesting') }}</span>
          <span :id="protectHelpId" class="text-[12px] leading-snug text-slate-300">
            {{ t('dashboard.dataSection.defaultRetentionSessionDeletionDoDelete') }}
          </span>
        </div>
        <button
          role="switch"
          :aria-checked="usage?.protected !== false"
          :aria-labelledby="protectId"
          :aria-describedby="protectHelpId"
          :class="[
            'relative shrink-0 mt-1 w-9 h-5 rounded-full ring-1 transition-colors',
            usage?.protected !== false ? 'bg-gold/80 ring-gold/40' : 'bg-white/10 ring-white/30 hover:bg-white/15',
          ]"
          @click="setProtect(usage?.protected === false, $event)"
        >
          <span
            :class="[
              'absolute top-0.5 left-0.5 w-4 h-4 rounded-full shadow transition-transform motion-reduce:transition-none',
              usage?.protected !== false ? 'translate-x-4 bg-ink' : 'bg-slate-300',
            ]"
          ></span>
        </button>
      </div>
      <div class="flex flex-wrap gap-2" role="radiogroup" :aria-label="t('dashboard.dataSection.keepCaptures')">
        <button
          v-for="days in usage?.choices || [0, 7, 14, 30]"
          :key="days"
          role="radio"
          :aria-checked="usage?.retention_days === days"
          :class="pill(usage?.retention_days === days)"
          @click="setRetention(days, $event)"
        >
          {{ t(RETENTION[days]) }}
        </button>
      </div>
      <p v-if="usage?.protected !== false && usage?.retention_days" class="text-[12px] leading-snug text-slate-300">
        {{ t('dashboard.dataSection.protectionRetentionPeriodStartsDeletingCaptures', { value1: t(RETENTION[usage.retention_days]) }) }}
      </p>
      <button :class="[pill(false), 'self-start']" :disabled="!canClear" @click="askClear">{{ t('dashboard.dataSection.deleteCapturesNow') }}</button>
      <div
        v-if="dialog"
        class="flex flex-wrap items-center gap-2 rounded-md bg-rose-500/10 ring-1 ring-rose-400/30 px-3 py-2"
        role="alertdialog"
        :aria-label="dialog.title"
        :aria-describedby="bodyId"
        @keydown.esc.stop="closeDialog"
      >
        <span :id="bodyId" class="flex-1 min-w-[200px] flex flex-col gap-1 text-[12px] leading-snug text-rose-100">
          <span>{{ dialog.body }}{{ dialog.warning ? ' ' : '' }}</span>
          <strong v-if="dialog.warning" class="font-semibold text-amber-200">{{ dialog.warning }}</strong>
        </span>
        <button
          ref="cancelButton"
          type="button"
          class="h-7 px-2 rounded-md text-[12px] text-slate-300 hover:text-white hover:bg-white/10 focus:outline-2 focus:outline-offset-2 focus:outline-gold"
          @click="closeDialog"
        >
          {{ t('dashboard.backupsSection.cancel') }}
        </button>
        <button type="button" class="h-7 px-2 rounded-md text-[12px] font-medium bg-rose-500/25 text-rose-100 hover:bg-rose-500/35" @click="confirmDialog">
          {{ dialog.action }}
        </button>
      </div>
      <p ref="removedLine" :class="removed ? 'text-[12px] text-slate-300 outline-none' : 'sr-only'" role="status" tabindex="-1">{{ removed }}</p>
      <p class="text-[12px] leading-snug text-slate-300">
        {{ t('dashboard.dataSection.deletingSessionAlsoRemovesMapCaptures') }}
      </p>
    </div>
  </section>
</template>
