<script setup>
import { t } from '../i18n/index.js';
import { languageRegistry } from '../i18n/languages.js';

import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId } from 'vue';
import PixelIcon from '../components/PixelIcon.vue';
import { useReducedMotion } from '../effects.js';
import { useSettings } from '../settings.js';
import { useBackdrop, useDialog } from './dialog.js';
import { playUiSound } from '../uiSounds.js';
import BackupsSettingsSection from './settings/BackupsSettingsSection.vue';
import CaptureSection from './settings/CaptureSection.vue';
import DataSettingsSection from './settings/DataSettingsSection.vue';
import MascotSection from './settings/MascotSection.vue';
import PricesSection from './settings/PricesSection.vue';
import PrivacySettingsSection from './settings/PrivacySettingsSection.vue';
import SessionsSection from './settings/SessionsSection.vue';
import SettingsSidebar from './settings/SettingsSidebar.vue';
import VisualSection from './settings/VisualSection.vue';
import { resolveSectionId, sectionById } from './settings/settingsIndex.js';
import './settings/settings.css';
import '../components/overlay-v12.css';

const props = defineProps({
  // Current price source ('ninja' | 'community').
  priceSource: { type: String, default: 'ninja' },
  // Current price state (league, dates by source and category).
  prices: { type: Object, default: null },
  // Result of the last manual price update attempt.
  priceResult: { type: Object, default: null },
  // Hideout time excluded from session time and Div/h including Hideout.
  pauseHideout: Boolean,
  // List of sessions saved in the database.
  sessions: { type: Array, default: () => [] },
  // ID of the active session in the engine.
  activeSession: { type: Number, default: null },
  // App startup behavior ('ask' | 'continue' | 'new').
  openMode: { type: String, default: 'ask' },
  // Minutes: with "Always ask", continue without asking if the previous session had a map more recently than this.
  openRecent: { type: Number, default: 30 },
  // Element that opened the dialog: gets focus back on close.
  returnTo: { type: Object, default: null },
  initialSection: { type: String, default: 'visual' },
  // Deletion requested: { id, name, maps, captures, crops } (counts null until the engine responds).
  forgetPreview: { type: Object, default: null },
  // Counter incremented when the engine returns an error deleting a session.
  deleteError: { type: Number, default: 0 },
  // Engine responses for disk usage, report preview, and support bundle result.
  dataInfo: { type: Object, default: () => ({ usage: null, preview: null, bundle: null }) },
  // Opt-in for anonymous submission of labeled crops.
  labelUpload: Boolean,
  // List of database backups and schema version ({ items, schema }) or null while loading.
  backups: { type: Object, default: null },
  backupUnavailable: { type: String, default: null },
  // Backup or restore command awaiting the engine ('backup_now' | 'backup_restore'), or false.
  backupBusy: { type: [String, Boolean], default: false },
  backupFeedback: { type: Object, default: null },
  // Name of the backup being restored.
  backupRestoring: { type: String, default: null },
  // New session requested: wait for the engine response.
  sessionBusy: Boolean,
  // Inventory key configured in the engine ({ key, confirmed }).
  inventoryKey: { type: Object, default: null },
  // Default suggestion read from the game configuration file.
  defaultInventoryKey: { type: String, default: 'I' },
});

const emit = defineEmits([
  'close',
  'new-session',
  'session',
  'delete-session',
  'confirm-delete',
  'cancel-delete',
  'price-source',
  'refresh-prices',
  'pause-hideout',
  'label-upload',
  'backup',
  'inventory-key',
]);

const backdrop = useBackdrop(() => emit('close'));
const settings = useSettings();
const reducedMotion = useReducedMotion(settings);
const titleId = useId();
const panel = ref(null);
const sidebar = ref(null);
const contentPane = ref(null);

const activeId = ref(resolveSectionId(props.initialSection));
const activeSection = computed(() => sectionById(activeId.value));
const previewCorner = ref('top-right');

const focusedSettingId = ref(null);
let focusTimer = null;
let pendingTargetId = null;

// Overlay settings: the overlay window takes no focus, so the mode goes through the main process.
const overlayMode = ref('extended');
onMounted(async () => {
  const saved = await window.truediv?.getMode?.();
  if (saved) overlayMode.value = saved;
});
function setOverlayMode(mode) {
  overlayMode.value = mode;
  window.truediv?.setMode?.(mode);
}
const showOverlay = () => window.truediv?.showOverlay?.();
const placeOverlay = (corner) => window.truediv?.placeOverlay?.(corner);

useDialog(panel, { close: () => emit('close'), returnTo: () => props.returnTo });

function selectSection(id) {
  const nextId = resolveSectionId(id);
  if (activeId.value !== nextId) playUiSound('tab');
  activeId.value = nextId;
  focusedSettingId.value = null;
  pendingTargetId = null;
  sidebar.value?.closeDropdown();
  nextTick(() => {
    if (contentPane.value) contentPane.value.scrollTop = 0;
  });
}

function focusSetting(id) {
  const root = contentPane.value;
  let target = root?.querySelector(`[data-setting-id~="${id}"]`);
  if (!target && id === 'mascot-sound') target = root?.querySelector('[data-setting-id~="mascot-show"]');
  if (!target) target = root?.firstElementChild;
  target?.scrollIntoView({ behavior: reducedMotion.value ? 'auto' : 'smooth', block: 'center' });
  target?.focus({ preventScroll: true });
}

async function selectResult(result) {
  if (!result) return;
  playUiSound('clickPrimary');
  const nextId = resolveSectionId(result.sectionId);
  const switched = activeId.value !== nextId;
  activeId.value = nextId;
  focusedSettingId.value = result.id;
  clearTimeout(focusTimer);
  focusTimer = setTimeout(() => {
    focusedSettingId.value = null;
  }, 1800);
  if (switched) {
    pendingTargetId = result.id;
    return;
  }
  await nextTick();
  focusSetting(result.id);
}

function onPanelEntered() {
  if (!pendingTargetId) return;
  const id = pendingTargetId;
  pendingTargetId = null;
  focusSetting(id);
}

function onPanelKeydown(event) {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault();
    sidebar.value?.focusSearch();
    return;
  }
  if (event.key === 'Escape' && (sidebar.value?.isSearchOpen() || sidebar.value?.hasQuery())) {
    event.preventDefault();
    event.stopPropagation();
    sidebar.value?.closeSearch();
    return;
  }
}

onBeforeUnmount(() => clearTimeout(focusTimer));
</script>

<template>
  <div
    class="settings-backdrop modal absolute inset-0 z-[60] flex items-center justify-center bg-black/70 backdrop-blur-[2px] p-6"
    @mousedown="backdrop.mousedown"
    @mouseup="backdrop.mouseup"
    @click="backdrop.click"
  >
    <div
      ref="panel"
      role="dialog"
      aria-modal="true"
      :aria-labelledby="titleId"
      class="settings-modal modal-panel w-full max-w-5xl h-[min(680px,100%)] flex bg-[#09090b] text-[#f4f4f5] rounded-2xl ring-1 ring-white/[0.09] overflow-hidden shadow-2xl"
      @keydown="onPanelKeydown"
    >
      <SettingsSidebar ref="sidebar" :active-id="activeId" :title-id="titleId" @select-section="selectSection" @select-result="selectResult" />

      <main class="flex-1 min-w-0 flex flex-col bg-[#09090b]">
        <header class="px-6 py-4 border-b flex items-center justify-between gap-4 shrink-0 bg-[#0d0d10]">
          <Transition name="t-text-swap" mode="out-in">
            <p :key="activeSection.id" class="text-[13px] text-[#d4d4d8] leading-snug min-w-0">{{ activeSection.subtitle }}</p>
          </Transition>
          <button
            type="button"
            class="w-8 h-8 shrink-0 rounded-full flex items-center justify-center text-[#a1a1aa] hover:text-white hover:bg-[#18181c]"
            :title="t('dashboard.dashboardCloseDialog.close')"
            :aria-label="t('settings.closeSettings')"
            data-autofocus
            @click="emit('close')"
          >
            <PixelIcon name="close" class="w-4 h-4" aria-hidden="true" />
          </button>
        </header>

        <div ref="contentPane" class="flex-1 overflow-y-auto p-6" @mousedown="sidebar?.closeDropdown()">
          <Transition name="t-panel" mode="out-in" @after-enter="onPanelEntered">
            <div :key="activeId" class="space-y-5">
              <div v-if="activeId === 'visual'" data-setting-id="language" tabindex="-1" class="flex flex-wrap items-center justify-between gap-2">
                <label for="interface-language" class="text-sm font-medium">{{ t('settings.language.label') }}</label>
                <select id="interface-language" v-model="settings.language" class="max-w-full rounded-md bg-[#18181c] px-3 py-2 text-sm ring-1 ring-white/15">
                  <option v-for="{ code, nativeName } in languageRegistry" :key="code" :value="code" :lang="code">{{ nativeName }}</option>
                </select>
              </div>
              <VisualSection
                v-if="activeId === 'visual'"
                v-model="settings"
                v-model:corner="previewCorner"
                :mode="overlayMode"
                :focused-setting-id="focusedSettingId"
                @mode="setOverlayMode"
                @corner="placeOverlay"
                @show-overlay="showOverlay"
              />

              <MascotSection v-else-if="activeId === 'mascot'" v-model="settings" :focused-setting-id="focusedSettingId" :session-id="activeSession" />

              <CaptureSection
                v-else-if="activeId === 'capture'"
                :inventory-key="inventoryKey"
                :default-inventory-key="defaultInventoryKey"
                :focused-setting-id="focusedSettingId"
                @inventory-key="emit('inventory-key', $event)"
              />

              <PricesSection
                v-else-if="activeId === 'prices'"
                :price-source="priceSource"
                :prices="prices"
                :price-result="priceResult"
                :focused-setting-id="focusedSettingId"
                @price-source="emit('price-source', $event)"
                @refresh-prices="emit('refresh-prices')"
              />

              <SessionsSection
                v-else-if="activeId === 'sessions'"
                :pause-hideout="pauseHideout"
                :sessions="sessions"
                :active-session="activeSession"
                :session-busy="sessionBusy"
                :open-mode="openMode"
                :open-recent="openRecent"
                :forget-preview="forgetPreview"
                :delete-error="deleteError"
                :focused-setting-id="focusedSettingId"
                @pause-hideout="emit('pause-hideout', $event)"
                @new-session="emit('new-session')"
                @session="(cmd, extra) => emit('session', cmd, extra)"
                @delete-session="(session) => emit('delete-session', session)"
                @confirm-delete="(id) => emit('confirm-delete', id)"
                @cancel-delete="emit('cancel-delete')"
              />

              <PrivacySettingsSection
                v-else-if="activeId === 'privacy'"
                :label-upload="labelUpload"
                :focused-setting-id="focusedSettingId"
                @label-upload="emit('label-upload', $event)"
              />

              <template v-else-if="activeId === 'backups'">
                <p
                  v-if="backupFeedback"
                  role="status"
                  class="text-[12px] break-words"
                  :class="backupFeedback.kind === 'error' ? 'text-rose-300' : 'text-emerald-300'"
                >
                  {{ backupFeedback.text }}
                </p>
                <BackupsSettingsSection
                  :backups="backups"
                  :unavailable="backupUnavailable"
                  :busy="backupBusy"
                  :restoring="backupRestoring"
                  :focused-setting-id="focusedSettingId"
                  @backup="(cmd, extra) => emit('backup', cmd, extra)"
                />
              </template>

              <DataSettingsSection v-else :data-info="dataInfo" :focused-setting-id="focusedSettingId" />
            </div>
          </Transition>
        </div>
      </main>
    </div>
  </div>
</template>
