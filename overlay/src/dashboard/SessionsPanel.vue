<script setup>
import { isSingular, t } from '../i18n/index.js';

// Configurações › Sessões: lista das sessões do jogador, renomear, continuar, excluir e o que
// fazer ao abrir o app. Sessão ≠ estratégia: estratégias (custo de entrada) ficam em outro lugar.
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
  // "Começar nova sessão" já pedido: espera a resposta do motor.
  starting: Boolean,
  openMode: { type: String, default: 'ask' },
  // Minutos: com "Sempre perguntar", continua sem perguntar se a sessão anterior teve mapa há menos disso.
  openRecent: { type: Number, default: 30 },
  // Exclusão pedida: { id, name, maps, captures, crops } (contagens null até o motor responder).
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
const nameInput = ref(null);
// Botão "Renomear" de cada linha: o foco volta para ele ao sair da edição.
const renameButtons = {};
async function stopRename(session) {
  editing.value = null;
  await nextTick();
  renameButtons[session.id]?.focus();
}

async function startRename(session) {
  editing.value = session.id;
  draft.value = sessionName(session);
  await nextTick();
  nameInput.value?.[0]?.select();
}
function saveRename(session) {
  const name = draft.value.trim();
  if (name && name !== sessionName(session)) emit('session', 'session_rename', { id: session.id, name });
  stopRename(session);
}
// Excluir: quando a sessão sai da lista, o foco vai para o "Renomear" da linha seguinte
// (ou da anterior, se era a última), e não para a raiz da página.
let pendingDelete = null;
const deleteButtons = {};
// C1 (QA de abuso da interface): depois de "Excluir sessão", a linha fica travada em "Excluindo…" até a lista nova
// chegar, e os cliques na lista são ignorados por um instante depois que ela some. Senão o 2º clique de um
// duplo clique cai no "Continuar" da linha de baixo, que sobe para o lugar dela.
const deleting = ref(null);
const guard = createClickGuard();
// Só da confirmação (as outras linhas seguem respondendo): conta de quando a prévia abre, muda ou reabre, e cada clique
// travado a renova. Senão um clique da mesma rajada confirma um número que ninguém leu.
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
  emit('delete-session', session); // pede as contagens; a confirmação aparece na linha
  await nextTick();
  cancelButton.value?.[0]?.focus(); // o foco fica no caminho seguro
}
function confirmDelete(session) {
  const early = confirmGuard.blocked();
  confirmGuard.hold();
  if (deleting.value || early || guard.blocked()) return;
  deleting.value = session.id;
  guard.hold(); // os próximos cliques do mesmo duplo/triplo clique não fazem nada
  deletingTimer = setTimeout(stopDeleting, 8000); // motor sem resposta: a linha volta a responder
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
// Erro do motor na exclusão: destrava. Id sumido da lista (por qualquer caminho): destrava também.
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
// O motor devolveu a prévia de novo (algo mudou no meio): a confirmação volta, destravada.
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
    pendingDelete = null; // cancelada ou feita: a próxima lista decide
    if (rows.some((row) => row.id === id)) return;
    stopDeleting();
    guard.hold(); // a lista acabou de subir embaixo do cursor
    await nextTick();
    renameButtons[neighbor]?.focus();
  },
);
const maps = (count) => `${count} ${isSingular(count) ? t('common.map') : t('common.maps')}`;
// Liga(s) da sessão (W7): as dos mapas dela; sem mapas, a liga em que ela começou.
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
              class="flex-1 min-w-0 h-7 px-2 rounded-md bg-black/30 ring-1 ring-white/10 text-[13px] text-slate-100"
              @keydown.esc.stop.prevent="stopRename(session)"
            />
            <button type="submit" :class="action">{{ t('dashboard.costProfiles.save') }}</button>
          </form>
          <span v-else class="truncate text-slate-100">
            {{ sessionName(session) }}
            <span v-if="session.id === props.active" class="ml-1 text-[11px] text-emerald-300">{{ t('dashboard.sessionsPanel.active') }}</span>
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
          <!-- A ativa não se exclui daqui: começa-se ou continua-se outra antes. -->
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
      <!-- Subopção de "Sempre perguntar" (indentada): pular a pergunta quando a sessão anterior é recente. -->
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
