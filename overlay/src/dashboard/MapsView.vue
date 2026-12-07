<script setup>
import { t } from '../i18n/index.js';

// Dashboard Maps view: period cards, stock, map history, and on the right, review,
// cost, and loot for the selected map (or all maps).
import KpiCards from './KpiCards.vue';
import LootPanel from './LootPanel.vue';
import MapLog from './MapLog.vue';
import MapStock from './MapStock.vue';
import RunCheck from './RunCheck.vue';
import RunCost from './RunCost.vue';
import UniqueChooser from './UniqueChooser.vue';
import PriceUpdateNotice from '../components/PriceUpdateNotice.vue';
import { inject, ref, watch } from 'vue';
import { ENGINE_WAIT } from '../engineTexts.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
const props = defineProps({
  live: { type: Object, required: true },
  history: { type: Object, required: true }, // useRunHistory
  mixed: { type: Object, default: null }, // league.js mixedNote
  pauseHideout: { type: Boolean, default: false },
  compact: { type: Boolean, default: false },
  wholeActive: { type: Boolean, default: false },
  sessionActive: { type: Boolean, default: false },
  jackpots: { type: Set, default: () => new Set() },
  runCheck: { type: Object, default: null },
  labelCatalog: { type: Array, default: () => [] },
  lootItems: { type: Array, default: () => [] },
  lootTitle: { type: String, default: '' },
  openId: { type: String, default: null },
  focusId: { type: String, default: null },
  dimmed: { type: Boolean, default: false },
  // Last engine error ({ text, kind }): the unique dialog stays open and shows the reason.
  lastError: { type: Object, default: null },
  undoNotice: { type: Object, default: null }, // "Undo" notice (the unique dialog repeats the button).
});
const range = defineModel('range', { type: String, required: true });
const emit = defineEmits(['select', 'open-detail', 'not-drop', 'focused', 'undo', 'restore']);
const api = window.truediv;
const needCatalog = () => props.labelCatalog.length || api.command('catalog', { scope: 'label' });
const setRunCost = (payload) => api.command('run_cost', payload);
// Unidentified unique in the selected map: open the naming dialog from the loot card.
const naming = ref(false);
watch(
  () => props.history.selectedRun.value?.started_at,
  () => (naming.value = false),
);
function openNaming() {
  needCatalog();
  naming.value = true;
}
function chooseUnique({ id, item_id }) {
  const run = props.history.selectedRun.value;
  if (run) api.command('unique_identify', { started_at: run.started_at, seed: run.seed, id, item_id });
}
// The engine confirmed: after the last piece is named, the dialog closes and focus goes to the chosen unique's card.
const focusChosen = ref(null);
function namedOne({ item_id, left }) {
  if (left > 0) return; // The dialog moves on to the next piece.
  naming.value = false;
  focusChosen.value = item_id;
}
// Undo from the dialog: without item_id, focus stays in the dialog (it does not move to the card behind it).
const undoInDialog = ({ cmd, id }) => emit('undo', { cmd, id });
function focused() {
  focusChosen.value = null;
  emit('focused');
}
</script>

<template>
  <PriceUpdateNotice :live="live" class="px-3 py-1.5 text-[12px]" />
  <KpiCards
    class="max-sm:grid-cols-1"
    :class="dimmed && 'opacity-40'"
    :totals="history.totals.value"
    :mixed="mixed"
    :cumulative="history.cumulative.value"
    :inventory="live.inventory_value"
    :inventory-unpriced="live.inventory_unpriced"
    :pause-hideout="pauseHideout"
    :compact="compact"
    :in-session="wholeActive"
    :show-inventory="sessionActive"
    :waiting="history.waiting.value"
    :confidence="history.confidence.value"
  />
  <MapStock v-if="sessionActive" :stock="live.map_stock" />
  <!-- M7 (UI abuse QA): minimum usable height. When it does not fit, the dashboard's main area scrolls. -->
  <div class="grid min-h-[380px] grid-cols-1 sm:flex-1 sm:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)] gap-4">
    <MapLog
      :runs="history.runs.value"
      :incomplete-runs="history.incompleteRuns?.value"
      :total="history.historyTotal.value"
      :selected="history.selected.value"
      :range="range"
      :loading="history.loading.value || history.waiting.value"
      :live="sessionActive && live.location === 'map' && !dimmed"
      :jackpots="jackpots"
      :compact="compact"
      :league="live.league"
      @select="emit('select', $event)"
      @range="range = $event"
    />
    <div class="min-h-0 min-w-0 flex flex-col gap-4 sm:overflow-y-auto sm:px-px sm:py-2 sm:scroll-py-2 sm:scroll-fade">
      <RunCheck
        v-if="history.selectedRun.value"
        :run="history.selectedRun.value"
        :check="runCheck"
        :catalog="labelCatalog"
        @command="api.command"
        @need-catalog="needCatalog"
      />
      <RunCost v-if="history.selectedRun.value" :run="history.selectedRun.value" :profiles="live.profiles" @set="setRunCost" />
      <LootPanel
        data-guide="loot"
        class="flex-1 min-h-[320px]"
        :items="lootItems"
        :loading="history.loading.value || history.waiting.value"
        :title="history.loading.value || history.waiting.value ? waitText(t('dashboard.lootPanel.loading')) : lootTitle"
        :selected="!!history.selectedRun.value"
        :icon="live.divine_icon"
        @clear="emit('select', null)"
        :open-id="openId"
        :can-exclude="!!history.selectedRun.value"
        :focus-id="focusChosen || focusId"
        @select="emit('open-detail', $event)"
        @not-drop="emit('not-drop', $event)"
        :excluded="history.selectedRun.value?.excluded || []"
        @restore="emit('restore', $event)"
        @identify="openNaming"
        @focused="focused"
      />
    </div>
  </div>
  <Transition name="modal">
    <UniqueChooser
      v-if="naming && history.selectedRun.value"
      :run="history.selectedRun.value"
      :catalog="labelCatalog"
      :last-error="lastError"
      :undo-notice="undoNotice"
      @undo="undoInDialog"
      @close="naming = false"
      @choose="chooseUnique"
      @named="namedOne"
    />
  </Transition>
</template>
