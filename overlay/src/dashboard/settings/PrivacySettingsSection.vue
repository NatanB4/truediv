<script setup>
import PrivacySection from '../PrivacySection.vue';

defineProps({
  labelUpload: Boolean,
  focusedSettingId: { type: String, default: null },
});

const emit = defineEmits(['label-upload']);
</script>

<template>
  <div
    data-setting-id="privacy-upload"
    tabindex="-1"
    :class="['surface-l1 rounded-2xl p-4 focus:outline-none', focusedSettingId === 'privacy-upload' && '!ring-2 !ring-white transition-shadow']"
  >
    <PrivacySection :label-upload="labelUpload" @label-upload="emit('label-upload', $event)" />
  </div>
</template>
