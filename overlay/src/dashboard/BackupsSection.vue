<script setup>
import { date, number } from '../format.js';

import { t } from '../i18n/index.js';

// Settings › Backups (W2): database backups the engine keeps in data/backups,
// "Back up now" and "Restore" with confirmation. The engine handles all the logic (truediv/db_backup.py).
// This only handles the list, requests, and confirmation. Restore first saves the current database and restarts the engine.
import { computed, inject, nextTick, ref, useId, watch } from 'vue';
import { ArrowPathIcon } from '@heroicons/vue/16/solid';
import { pill } from './ui.js';
import { ENGINE_WAIT, engineMessageText } from '../engineTexts.js';
import DatabaseRecovery from './DatabaseRecovery.vue';
import { DATABASE_RECOVERY } from './useDatabaseRecovery.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
const recovery = inject(DATABASE_RECOVERY, null);
const props = defineProps({
  // Engine response, failure to list, or null while checking.
  backups: { type: Object, default: null },
  // Engine status message explaining why backup commands cannot run.
  unavailable: { type: String, default: null },
  // Backup or restore in progress ('backup_now' | 'backup_restore'), or false: the buttons wait (useActionLocks.js).
  busy: { type: [String, Boolean], default: false },
  // Name of the backup being restored.
  restoring: { type: String, default: null },
});
const emit = defineEmits(['backup']);

const KIND = {
  get daily() {
    return t('dashboard.backupsSection.daily');
  },
  get manual() {
    return t('dashboard.backupsSection.created');
  },
  get pre_migration() {
    return t('dashboard.backupsSection.beforeDatabaseUpdate');
  },
  get pre_restore() {
    return t('dashboard.backupsSection.beforeRestore');
  },
};
const titleId = useId();
const unavailableId = useId();
const confirming = ref(null); // Name of the backup with confirmation open.
const cancelButton = ref(null);
const items = computed(() => props.backups?.items ?? null);
const copying = computed(() => props.busy === 'backup_now');
watch(items, () => (confirming.value = null));

const when = (iso) => date(iso, { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
function size(bytes) {
  if (bytes >= 1024 * 1024) return `${number(bytes / 1024 / 1024, { maximumFractionDigits: 1 })} MB`;
  return `${number(Math.max(1, Math.round(bytes / 1024)))} KB`;
}
const rowButtons = {};
async function ask(item) {
  if (!item.restorable || props.busy !== false) return;
  confirming.value = item.name;
  await nextTick();
  cancelButton.value?.[0]?.focus(); // Focus moves to "Cancel" so accidentally pressing Enter does not restore.
}
function restore(item) {
  if (!item.restorable || props.busy !== false || confirming.value !== item.name) return;
  confirming.value = null;
  emit('backup', 'backup_restore', { name: item.name, confirm: true });
  rowButtons[item.name]?.focus(); // The confirmation goes away and focus returns to the row.
}
</script>

<template>
  <section class="flex flex-col gap-4" :aria-labelledby="titleId">
    <div class="flex items-center justify-between gap-3">
      <h3 :id="titleId" class="text-[13px] font-semibold text-slate-100">{{ t('dashboard.backupsSection.backups') }}</h3>
      <button
        :class="[pill(false), 'inline-flex items-center gap-2']"
        :disabled="busy !== false || !!unavailable"
        :aria-describedby="unavailable ? unavailableId : undefined"
        @click="emit('backup', 'backup_now')"
      >
        <ArrowPathIcon :class="['w-3.5 h-3.5', copying && 'animate-spin motion-reduce:animate-none']" aria-hidden="true" />
        {{ copying ? t('dashboard.backupsSection.creatingBackup') : t('dashboard.backupsSection.backNow') }}
      </button>
    </div>
    <p class="-mt-2 text-[12px] leading-snug text-slate-300">
      {{ t('dashboard.backupsSection.truedivBacksDatabaseMapsSessionsStrategies') }}
    </p>

    <DatabaseRecovery v-if="recovery?.problem.value" />
    <p v-else-if="unavailable" :id="unavailableId" role="status" class="text-[12px] text-amber-200">{{ unavailable }}</p>
    <p v-else-if="!items" role="status" class="text-[12px] text-slate-300">
      {{ backups?.error ? t('dashboard.backupsSection.couldCheckBackupsRightNow') : waitText(t('dashboard.backupsSection.checkingBackups')) }}
    </p>
    <p v-else-if="!items.length" class="text-[12px] text-slate-300">{{ t('dashboard.backupsSection.backupsFoundCreateOneNow') }}</p>
    <ul
      v-else
      class="flex flex-col divide-y divide-white/[0.06] rounded-lg ring-1 ring-white/[0.07]"
      :aria-label="t('dashboard.backupsSection.databaseBackups')"
    >
      <li v-for="item in items" :key="item.name" class="flex flex-col gap-2 px-3 py-2">
        <div class="flex items-center gap-3">
          <div class="flex-1 min-w-0">
            <span class="block font-mono text-[12px] tabular-nums text-slate-100">{{ when(item.at) }}</span>
            <span class="block text-[11px] text-slate-300 truncate"
              >{{ KIND[item.kind] || item.kind }}<template v-if="item.size != null"> · {{ size(item.size) }}</template
              ><template v-if="item.schema != null"> {{ t('dashboard.backupsSection.databaseVersion', { schema: item.schema }) }}</template></span
            >
          </div>
          <button
            :ref="(el) => (rowButtons[item.name] = el)"
            class="h-7 px-2 rounded-md text-[12px] text-slate-300 hover:text-white hover:bg-white/10 disabled:opacity-50 disabled:hover:bg-transparent disabled:cursor-not-allowed aria-disabled:opacity-50 aria-disabled:hover:bg-transparent aria-disabled:cursor-not-allowed"
            :disabled="!item.restorable"
            :aria-disabled="busy !== false || undefined"
            :aria-expanded="confirming === item.name"
            @click="ask(item)"
          >
            {{ busy === 'backup_restore' && restoring === item.name ? t('dashboard.backupsSection.restoring') : t('dashboard.backupsSection.restore') }}
          </button>
        </div>
        <p v-if="item.reason_message || item.reason" class="text-[12px] text-slate-300">{{ engineMessageText(item.reason_message ?? item.reason) }}</p>
        <div
          v-if="item.restorable && confirming === item.name"
          class="flex flex-col gap-2 rounded-md bg-rose-500/[0.07] ring-1 ring-rose-400/25 p-3"
          role="group"
          :aria-label="t('dashboard.backupsSection.confirmRestoreBackup', { value1: when(item.at) })"
        >
          <p class="text-[12px] leading-snug text-slate-200">
            {{ t('dashboard.backupsSection.restoreBackup') }} <span class="font-semibold text-slate-100">{{ when(item.at) }}</span>{{
              t('dashboard.backupsSection.mapsSessionsStrategiesReviewsReturnHow')
            }}
          </p>
          <div class="flex justify-end gap-2">
            <button ref="cancelButton" class="h-8 px-3 rounded-md text-[12px] text-slate-200 hover:bg-white/10" @click="confirming = null">
              {{ t('dashboard.backupsSection.cancel') }}
            </button>
            <button
              class="h-8 px-3 rounded-md text-[12px] font-medium bg-rose-500/80 text-white hover:bg-rose-500 disabled:opacity-50"
              :disabled="busy !== false"
              @click="restore(item)"
            >
              {{ t('dashboard.backupsSection.restoreBackup2') }}
            </button>
          </div>
        </div>
      </li>
    </ul>
  </section>
</template>
