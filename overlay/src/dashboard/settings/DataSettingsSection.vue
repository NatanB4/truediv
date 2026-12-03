<script setup>
import DataSection from '../DataSection.vue';

defineProps({
  dataInfo: { type: Object, required: true },
  focusedSettingId: { type: String, default: null },
});
</script>

<template>
  <div
    data-setting-id="data-support data-retention"
    tabindex="-1"
    :class="[
      'surface-l1 rounded-2xl p-4 focus:outline-none',
      (focusedSettingId === 'data-support' || focusedSettingId === 'data-retention') && '!ring-2 !ring-white transition-shadow',
    ]"
  >
    <DataSection :info="dataInfo" />
  </div>
</template>
