<script setup>
import { isSingular, t } from '../i18n/index.js';

// Settings › Sessions: list the player's sessions, rename, continue, delete, and choose what to
// do on app startup. Session ≠ strategy: strategies (entry cost) are elsewhere.
import { computed, inject, nextTick, onBeforeUnmount, ref, useId, watch } from 'vue';
import { REASONS } from '../confidence.js';
import { signed } from '../format.js';
import { receiptLeagues } from '../league.js';
import { sessionDates, sessionName } from './sessions.js';
import { sessionDeleteText } from './captureDialog.js';
import { pill } from './ui.js';
import { createClickGuard } from './clickGuard.js';
import { ENGINE_WAIT } from '../engineTexts.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
const props = defineProps({
  sessions: { type: Array, default: () => [] },
  active: { type: Number, default: null },
  // "Start new session" already requested: wait for the engine response.
  starting: Boolean,
  openMode: { type: String, default: 'ask' },
  // Minutes: with "Always ask", continue without asking if the previous session had a map more recently than this.
  openRecent: { type: Number, default: 30 },
  // Deletion requested: { id, name, maps, captures, crops } (counts null until the engine responds).
  forgetPreview: { type: Object, default: null },
  deleteError: { type: Number, default: 0 },
});
const emit = defineEmits(['new-session', 'session', 'delete-session', 'confirm-delete', 'cancel-delete']);

const OPEN_MODES = computed(() => [
  ['ask', t('dashboard.sessionsPanel.alwaysAsk')],
  ['continue', t('dashboard.sessionsPanel.alwaysContinue')],
  ['new', t('dashboard.sessionsPanel.alwaysStartNew')],
]);
const openId = useId();
const recentId = useId();
const RECENT = computed(() => [
  [0, t('dashboard.sessionsPanel.never')],
  [15, '15 min'],
  [30, '30 min'],
  [60, '1 h'],
]);
const editing = ref(null);
const draft = ref('');
const nameInvalid = ref(false);
const nameErrorId = useId();
const nameInput = ref(null);
// Each row's "Rename" button: focus returns to it when leaving edit mode.
const renameButtons = {};
async function stopRename(session) {
  editing.value = null;
  await nextTick();
  renameButtons[session.id]?.focus();
}

async function startRename(session) {
  editing.value = session.id;
  nameInvalid.value = false;
  draft.value = sessionName(session);
  await nextTick();
  nameInput.value?.[0]?.select();
}
function saveRename(session) {
  const name = draft.value.replace(/\p{Cc}/gu, '').trim();
  if (!name) {
    nameInvalid.value = true;
    return;
  }
  if (name !== sessionName(session)) emit('session', 'session_rename', { id: session.id, name });
  stopRename(session);
}
// Delete: when the session leaves the list, focus goes to "Rename" on the next row
// (or previous row if it was the last), rather than to the page root.
let pendingDelete = null;
const deleteButtons = {};
// C1 (UI abuse QA): after "Delete session", the row stays locked on "Deleting…" until the new list
// arrives, and list clicks are ignored briefly after it disappears. Otherwise the second click of a
// double-click hits "Continue" on the row below, which moves up into its place.
const deleting = ref(null);
const guard = createClickGuard();
// Confirmation only (other rows remain responsive): starts when the preview opens, changes, or reopens. Each blocked click
// renews it. Otherwise a click from the same burst confirms a number nobody read.
const confirmGuard = createClickGuard();
let deletingTimer = null;
function act(fn) {
  if (deleting.value || guard.blocked()) return;
  fn();
}
function stopDeleting() {
  clearTimeout(deletingTimer);
  deleting.value = null;
}
onBeforeUnmount(() => clearTimeout(deletingTimer));
const cancelButton = ref(null);
async function askDelete(session) {
  emit('delete-session', session); // Request the counts. Confirmation appears in the row.
  await nextTick();
  cancelButton.value?.[0]?.focus(); // Focus stays on the safe path.
}
function confirmDelete(session) {
  const early = confirmGuard.blocked();
  confirmGuard.hold();
  if (deleting.value || early || guard.blocked()) return;
  deleting.value = session.id;
  guard.hold(); // Further clicks from the same double- or triple-click do nothing.
  deletingTimer = setTimeout(stopDeleting, 8000); // Engine unresponsive: the row becomes responsive again.
  const rows = props.sessions;
  const index = rows.findIndex((row) => row.id === session.id);
  const neighbor = rows[index + 1] || rows[index - 1] || null;
  pendingDelete = { id: session.id, neighbor: neighbor?.id ?? null };
  emit('confirm-delete', session.id);
}
async function cancelDelete(session) {
  emit('cancel-delete');
  await nextTick();
  deleteButtons[session.id]?.focus();
}
// Engine error on delete: unlock. ID disappeared from the list (by any route): unlock too.
watch(
  () => props.deleteError,
  () => stopDeleting(),
);
watch(
  () => props.sessions,
  (rows) => {
    if (deleting.value !== null && !rows.some((row) => row.id === deleting.value)) stopDeleting();
  },
);
// The engine returned the preview again (something changed in the meantime): confirmation returns unlocked.
watch(
  () => props.forgetPreview,
  (preview) => {
    if (preview) confirmGuard.hold();
    if (preview && preview.id === deleting.value) stopDeleting();
  },
);
watch(
  () => props.sessions,
  async (rows) => {
    if (!pendingDelete) return;
    const { id, neighbor } = pendingDelete;
    pendingDelete = null; // Canceled or completed: the next list decides.
    if (rows.some((row) => row.id === id)) return;
    stopDeleting();
    guard.hold(); // The list just moved up under the cursor.
    await nextTick();
    renameButtons[neighbor]?.focus();
  },
);
const maps = (count) => `${count} ${isSingular(count) ? t('common.map') : t('common.maps')}`;
// Session league(s) (W7): those of its maps. With no maps, the league it started in.
const leaguesOf = (session) => receiptLeagues(session.leagues?.length ? session.leagues : session.league ? [{ league: session.league, maps: 0 }] : []);
const action = 'h-7 px-2 rounded-md text-[12px] text-slate-300 hover:text-white hover:bg-white/10';
</script>

<template>
  <div class="flex flex-col gap-3">
    <div class="flex items-center justify-between gap-3">
      <span class="label">{{ t('dashboard.sessionsPanel.sessions') }}</span>
      <button
        class="h-8 px-3 rounded-md text-[12px] font-medium bg-gold/15 text-gold ring-1 ring-gold/30 hover:bg-gold/25 transition-colors disabled:opacity-50"
        :disabled="starting"
        @click="emit('new-session')"
      >
        {{ t('dashboard.sessionsPanel.startNewSession') }}
      </button>
    </div>
    <span class="text-[12px] text-slate-300 -mt-1">{{ t('dashboard.sessionsPanel.sessionPeriodPlayStartsFreshWithout') }}</span>
    <ul
      :class="['flex flex-col divide-y divide-white/[0.06] rounded-lg ring-1 ring-white/[0.07]', deleting && 'pointer-events-none']"
      :aria-label="t('dashboard.sessionsPanel.sessions2')"
      :aria-busy="Boolean(deleting)"
    >
      <li v-for="session in props.sessions" :key="session.id" class="flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2">
        <div class="flex-1 min-w-0 flex flex-col">
          <form v-if="editing === session.id" class="flex gap-1" @submit.prevent="saveRename(session)">
            <input
              ref="nameInput"
              v-model="draft"
              maxlength="60"
              :aria-label="t('dashboard.sessionsPanel.sessionName')"
              :aria-invalid="nameInvalid || undefined"
              :aria-describedby="nameInvalid ? nameErrorId : undefined"
              class="flex-1 min-w-0 h-7 px-2 rounded-md bg-black/30 ring-1 ring-white/10 text-[13px] text-slate-100"
              @keydown.esc.stop.prevent="stopRename(session)"
              @input="nameInvalid = false"
            />
            <button type="submit" :class="action">{{ t('dashboard.costProfiles.save') }}</button>
          </form>
          <span v-else class="truncate text-slate-100">
            {{ sessionName(session) }}
            <span v-if="session.id === props.active" class="ml-1 text-[11px] text-emerald-300">{{ t('dashboard.sessionsPanel.active') }}</span>
          </span>
          <span v-if="editing === session.id && nameInvalid" :id="nameErrorId" class="text-[11px] text-amber-200" role="alert">
            {{ t('dashboard.sessionsPanel.nameRequired') }}
          </span>
          <span class="text-[11px] text-slate-300 font-mono">
            {{ sessionDates(session) }} · <span class="whitespace-nowrap">{{ maps(session.maps) }}</span> ·
            <span :class="['whitespace-nowrap', session.profit_divine < 0 ? 'text-rose-300' : 'text-emerald-300']"
              >{{ t('dashboard.sessionsPanel.div', { value1: signed(session.profit_divine) })
              }}<span v-if="session.unreadable > 0" class="font-bold text-amber-300" aria-hidden="true"> ?</span></span
            >
          </span>
          <span v-if="session.unreadable > 0" class="text-[11px] text-amber-200">
            {{ REASONS.unreadable(session.unreadable) }}
          </span>
          <span
            v-if="leaguesOf(session)"
            :class="['text-[11px] truncate', session.leagues?.length > 1 ? 'text-amber-200' : 'text-slate-300']"
            :title="leaguesOf(session)"
          >
            {{ leaguesOf(session) }}
          </span>
        </div>
        <div v-if="editing !== session.id" class="flex items-center gap-1 shrink-0">
          <button v-if="session.maps" :class="action" @click="act(() => emit('session', 'session_receipt', { session: session.id }))">
            {{ t('dashboard.sessionsPanel.receipt') }}
          </button>
          <button :ref="(el) => (renameButtons[session.id] = el)" :class="action" @click="act(() => startRename(session))">
            {{ t('dashboard.sessionsPanel.rename') }}
          </button>
          <button v-if="session.id !== props.active" :class="action" @click="act(() => emit('session', 'session_activate', { id: session.id }))">
            {{ t('dashboard.sessionPrompt.continue') }}
          </button>
          <!-- The active session cannot be deleted here. Start or continue another one first. -->
          <button
            v-if="session.id !== props.active"
            :ref="(el) => (deleteButtons[session.id] = el)"
            :class="[action, 'hover:!text-rose-200 hover:!bg-rose-500/20']"
            @click="act(() => askDelete(session))"
          >
            {{ t('dashboard.sessionsPanel.delete') }}
          </button>
        </div>
        <p
          v-if="deleting === session.id"
          class="basis-full rounded-md bg-rose-500/10 ring-1 ring-rose-400/30 px-3 py-2 text-[12px] text-rose-100"
          role="status"
        >
          {{ t('dashboard.sessionsPanel.deletingSession') }}
        </p>
        <div
          v-else-if="forgetPreview?.id === session.id"
          class="basis-full flex flex-wrap items-center gap-2 rounded-md bg-rose-500/10 ring-1 ring-rose-400/30 px-3 py-2"
          role="alertdialog"
          :aria-label="t('dashboard.sessionsPanel.deleteSession', { name: sessionName(session) })"
          @keydown.esc.stop.prevent="cancelDelete(session)"
        >
          <span class="flex-1 min-w-[200px] text-[12px] leading-snug text-rose-100" aria-live="polite">{{
            sessionDeleteText({ ...forgetPreview, name: sessionName(session) })
          }}</span>
          <button
            ref="cancelButton"
            type="button"
            :class="[action, 'focus:outline-2 focus:outline-offset-2 focus:outline-gold']"
            @click="cancelDelete(session)"
          >
            {{ t('dashboard.backupsSection.cancel') }}
          </button>
          <button
            type="button"
            class="h-7 px-2 rounded-md text-[12px] font-medium bg-rose-500/25 text-rose-100 hover:bg-rose-500/35 disabled:opacity-50"
            :disabled="forgetPreview.captures == null"
            @click="confirmDelete(session)"
          >
            {{ t('dashboard.sessionsPanel.deleteSession2') }}
          </button>
        </div>
      </li>
      <li v-if="!props.sessions.length" class="px-3 py-2 text-[12px] text-slate-300">{{ waitText(t('dashboard.sessionsPanel.loadingSessions')) }}</li>
    </ul>
    <div class="flex flex-col gap-2">
      <span :id="openId" class="label">{{ t('dashboard.sessionsPanel.appLaunch') }}</span>
      <div class="flex flex-wrap gap-2" role="radiogroup" :aria-labelledby="openId">
        <button
          v-for="[key, label] in OPEN_MODES"
          :key="key"
          role="radio"
          :aria-checked="props.openMode === key"
          :class="pill(props.openMode === key)"
          @click="emit('session', 'session_open_mode', { value: key })"
        >
          {{ label }}
        </button>
      </div>
      <!-- Indented sub-option under "Always ask": skip the question if the previous session is recent. -->
      <div v-if="props.openMode === 'ask'" class="flex flex-col gap-2 pl-4">
        <span :id="recentId" class="mt-1 text-[12px] text-slate-300">{{ t('dashboard.sessionsPanel.skipPromptPreviousSessionHadMap') }}</span>
        <div class="flex flex-wrap gap-2" role="radiogroup" :aria-labelledby="recentId">
          <button
            v-for="[minutes, label] in RECENT"
            :key="minutes"
            role="radio"
            :aria-checked="props.openRecent === minutes"
            :class="pill(props.openRecent === minutes)"
            @click="emit('session', 'session_open_recent', { value: minutes })"
          >
            {{ label }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
