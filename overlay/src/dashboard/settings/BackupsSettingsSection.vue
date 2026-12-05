<script setup>
import BackupsSection from '../BackupsSection.vue';

defineProps({
  backups: { type: Object, default: null },
  unavailable: { type: String, default: null },
  busy: { type: [String, Boolean], default: false },
  restoring: { type: String, default: null },
  focusedSettingId: { type: String, default: null },
});

const emit = defineEmits(['backup']);
</script>

<template>
  <div
    data-setting-id="backups-list"
    tabindex="-1"
    :class="['surface-l1 rounded-2xl p-4 focus:outline-none', focusedSettingId === 'backups-list' && '!ring-2 !ring-white transition-shadow']"
  >
    <BackupsSection :backups="backups" :busy="busy" :restoring="restoring" :unavailable="unavailable" @backup="(cmd, extra) => emit('backup', cmd, extra)" />
  </div>
</template>
