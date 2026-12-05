<script setup>
import { t } from '../i18n/index.js';

// W6: dashboard startup check. When open, it shows only what needs action, each row with a
// button to resolve it. The rest becomes a summary ("4 up to date · 1 waiting") with "View all".
// Waiting for the game or engine is expected and stays in the summary.
import { computed, inject, nextTick, onMounted, ref, watch } from 'vue';
import { CheckCircleIcon, ExclamationTriangleIcon, MinusCircleIcon } from '@heroicons/vue/16/solid';
import { startupChecks } from '../engineHealth.js';
import { ENGINE_WAIT } from '../engineTexts.js';
import { clientLogNeed, useClientLog } from '../clientLog.js';
import ClientLogSetup from './ClientLogSetup.vue';
import KeyRiskNotice from './KeyRiskNotice.vue';

const props = defineProps({
  live: { type: Object, required: true },
  // The league banner (LeagueBanner) is visible, so remove the league row here to avoid repeating the request.
  leagueInBanner: Boolean,
});
// `blocking`: a problem is visible (Breu's guide waits, with one item asking for attention at a time).
// `log-blocking`: the Client.txt step is visible (Breu's guide does not run over it).
const emit = defineEmits(['open-settings', 'refresh-prices', 'blocking', 'log-blocking']);

const api = window.truediv;
const waitText = inject(ENGINE_WAIT, (loading) => loading);
const display = ref(null);
const note = ref('');
const showAll = ref(false);
const hidden = ref(false);
const noteEl = ref(null);
// Missing (or empty) Client.txt: the first-use step (ClientLogSetup) replaces the row.
const clientLog = useClientLog();
const logNeed = computed(() => clientLogNeed(clientLog.status.value));

async function measure() {
  display.value = (await api.displayCheck?.()) || null;
}
onMounted(measure);
// The overlay may have been shown or moved with the buttons: measure again when the state arrives.
watch(() => props.live.alive, measure);

const rows = computed(() =>
  startupChecks(props.live, display.value, Date.now(), waitText).filter(
    (row) => !(props.leagueInBanner && row.id === 'league') && !(logNeed.value && row.id === 'log'),
  ),
);
const problems = computed(() => rows.value.filter((row) => row.ok === false));
const okCount = computed(() => rows.value.filter((row) => row.ok === true).length);
const waiting = computed(() => rows.value.filter((row) => row.ok === null).length);
const visible = computed(() => (showAll.value ? rows.value : problems.value));
const summary = computed(() =>
  [t('dashboard.startupCheck.date', { okCount: okCount.value }), waiting.value && t('dashboard.startupCheck.waitingCount', { count: waiting.value })]
    .filter(Boolean)
    .join(' · '),
);
watch(
  () => problems.value.length > 0 && !hidden.value,
  (on) => emit('blocking', on),
  { immediate: true },
);
watch(
  () => logNeed.value !== null,
  (on) => emit('log-blocking', on),
  { immediate: true },
);
// The Client.txt card counts as an item to resolve in the header.
const problemCount = computed(() => problems.value.length + (logNeed.value ? 1 : 0));

async function act(action) {
  note.value = '';
  if (action.kind === 'choose-log') {
    const result = await clientLog.choose();
    if (result.message) note.value = result.message;
  } else if (action.kind === 'settings-key') emit('open-settings', 'capture');
  else if (action.kind === 'refresh-prices') emit('refresh-prices');
  else if (action.kind === 'show-overlay') api.showOverlay();
  else if (action.kind === 'place-overlay') api.placeOverlay('top-right');
  setTimeout(measure, 300);
}

// Response from the Client.txt step. If the step disappears (file found), move focus to the message.
async function setupNote(message) {
  note.value = message;
  await nextTick();
  if (!logNeed.value) noteEl.value?.focus();
}
</script>

<template>
  <div class="flex flex-col gap-3">
    <ClientLogSetup @note="setupNote" />
    <section class="rounded-lg bg-white/[0.03] ring-1 ring-white/[0.06] text-[12px]" :aria-label="t('dashboard.startupCheck.startupCheck')">
      <div class="flex items-center gap-2 px-3 h-9 text-slate-200">
        <ExclamationTriangleIcon v-if="problemCount" class="w-4 h-4 text-amber-300" aria-hidden="true" />
        <CheckCircleIcon v-else class="w-4 h-4 text-emerald-400" aria-hidden="true" />
        <span class="font-medium">
          {{ problemCount ? t('dashboard.startupCheck.problemsToFix', { count: problemCount }) : t('dashboard.startupCheck.checkAllClear') }}
        </span>
        <span class="text-slate-400 truncate">{{ summary }}</span>
        <button class="ml-auto text-slate-300 hover:text-white" :aria-expanded="showAll" @click="showAll = !showAll">
          {{ showAll ? t('dashboard.startupCheck.showLess') : t('dashboard.startupCheck.showAll') }}
        </button>
        <button v-if="problems.length && !showAll" class="text-slate-300 hover:text-white" @click="hidden = !hidden">
          {{ hidden ? t('common.show') : t('common.hide') }}
        </button>
      </div>
      <ul v-if="visible.length && (showAll || !hidden)" class="flex flex-col divide-y divide-white/[0.05] px-3 pb-2">
        <li v-for="row in visible" :key="row.id" class="flex flex-wrap items-center gap-2 py-1.5 min-w-0">
          <KeyRiskNotice v-if="row.warning" class="basis-full" />
          <CheckCircleIcon v-if="row.ok === true" class="w-4 h-4 shrink-0 text-emerald-400" :aria-label="t('dashboard.startupCheck.ok')" />
          <ExclamationTriangleIcon v-else-if="row.ok === false" class="w-4 h-4 shrink-0 text-amber-300" :aria-label="t('dashboard.startupCheck.attention')" />
          <MinusCircleIcon v-else class="w-4 h-4 shrink-0 text-slate-500" :aria-label="t('dashboard.startupCheck.pending')" />
          <span class="flex flex-col flex-1 min-w-0">
            <span class="text-slate-100 truncate">{{ row.label }}</span>
            <span class="text-slate-400 truncate" :title="row.detail">{{ row.detail }}</span>
          </span>
          <button
            v-if="row.action?.kind"
            class="ml-auto shrink-0 px-2 h-7 rounded-md bg-white/[0.06] hover:bg-white/10 text-slate-100"
            @click="act(row.action)"
          >
            {{ row.action.label }}
          </button>
          <span v-else-if="row.action" class="ml-auto shrink-0 text-slate-400">{{ row.action.label }}</span>
        </li>
      </ul>
      <p ref="noteEl" :class="note ? 'px-3 pb-2 text-slate-300 outline-none' : 'sr-only'" role="status" tabindex="-1">{{ note }}</p>
    </section>
  </div>
</template>
