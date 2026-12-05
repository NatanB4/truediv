<script setup>
import { ref } from 'vue';
import CostProfiles from './CostProfiles.vue';
import LeagueDialog from './LeagueDialog.vue';
import SessionPrompt from './SessionPrompt.vue';
import SettingsModal from './SettingsModal.vue';

const props = defineProps(['costs', 'live', 'engine', 'restarting', 'showSettings', 'showLeague', 'sessions', 'locks', 'settings', 'command']);
defineEmits([
  'retry',
  'answer-prompt',
  'dismiss-prompt',
  'update:showLeague',
  'choose-league',
  'close-settings',
  'new-session',
  'price-source',
  'refresh-prices',
  'pause-hideout',
]);

const showCosts = ref(false);
function openCosts() {
  showCosts.value = true;
  if (!props.costs.catalog.length) props.command('catalog');
  // Cached prices for tablets and waystones (expanded catalog) for cost per use (N2).
  if (!props.costs.labelCatalog.length) props.command('catalog', { scope: 'label' });
}
const saveProfile = (payload) => props.command('profile_save', payload);
const activateProfile = (id) => props.command('profile_activate', { id });

defineExpose({ openCosts });
</script>

<template>
  <Transition name="modal">
    <SessionPrompt
      v-if="live.session_prompt && !showSettings"
      :prompt="live.session_prompt"
      :engine="engine.status.value"
      :restarting="restarting"
      @retry="$emit('retry')"
      @dismiss="$emit('dismiss-prompt')"
      @answer="(...args) => $emit('answer-prompt', ...args)"
    />
  </Transition>

  <Transition name="modal">
    <LeagueDialog
      v-if="showLeague && live.league"
      :league="live.league"
      :map-open="live.current?.active === true"
      @close="$emit('update:showLeague', false)"
      @choose="$emit('choose-league', $event)"
    />
  </Transition>

  <Transition name="settings-dialog">
    <SettingsModal
      v-if="showSettings"
      :initial-section="settings.section"
      :price-source="live.price_source"
      :prices="live.prices"
      :price-result="settings.priceResult"
      :pause-hideout="settings.pauseHideout"
      :return-to="settings.gear"
      @close="$emit('close-settings')"
      :sessions="sessions.list.value"
      :active-session="live.session_info?.id ?? null"
      :open-mode="live.session_info?.open_mode ?? 'ask'"
      :open-recent="live.session_info?.open_recent ?? 30"
      @new-session="$emit('new-session')"
      @session="command"
      @delete-session="sessions.remove"
      :forget-preview="sessions.forgetPreview.value"
      :delete-error="sessions.deleteError.value"
      @confirm-delete="sessions.confirmRemove"
      @cancel-delete="sessions.cancelRemove"
      @price-source="$emit('price-source', $event)"
      @refresh-prices="$emit('refresh-prices')"
      @pause-hideout="$emit('pause-hideout', $event)"
      :label-upload="!!live.label_upload"
      :data-info="settings.dataInfo"
      @label-upload="command('label_upload_set', { on: $event })"
      :backups="settings.backups"
      :backup-unavailable="settings.backupUnavailable"
      :backup-busy="locks.busy.backup"
      :backup-feedback="locks.copyFeedback.value"
      :backup-restoring="locks.restoring.value"
      :session-busy="locks.busy.session !== false"
      @backup="locks.backup"
      :inventory-key="live.health?.inventory_key ?? null"
      :default-inventory-key="live.health?.default_inventory_key ?? 'I'"
      @inventory-key="command('inventory_key_set', $event)"
    />
  </Transition>
  <CostProfiles
    v-if="showCosts"
    :profiles="live.profiles"
    :active="live.active_profile"
    :catalog="costs.catalog"
    :cache-catalog="costs.labelCatalog"
    :exalted-per-divine="live.exalted_per_divine"
    :save-reply="costs.profileSaveReply"
    @close="showCosts = false"
    @save="saveProfile"
    :deleting="locks.busy.profile"
    @delete="locks.deleteProfile"
    @activate="activateProfile"
    @tablet-new="command('tablet_new', $event)"
  />
</template>
