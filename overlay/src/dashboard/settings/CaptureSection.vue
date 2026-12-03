<script setup>
import ClientLogSection from '../ClientLogSection.vue';
import InventoryKeySection from '../InventoryKeySection.vue';

defineProps({
  inventoryKey: { type: Object, default: null },
  defaultInventoryKey: { type: String, default: 'I' },
  focusedSettingId: { type: String, default: null },
});

const emit = defineEmits(['inventory-key']);
const focusRing = (id, focused) => (focused === id ? '!ring-2 !ring-white transition-shadow' : '');
</script>

<template>
  <div data-setting-id="capture-log" tabindex="-1" :class="['surface-l1 rounded-2xl p-4 focus:outline-none', focusRing('capture-log', focusedSettingId)]">
    <ClientLogSection />
  </div>
  <div class="divider-h"></div>
  <div data-setting-id="capture-key" tabindex="-1" :class="['surface-l1 rounded-2xl p-4 focus:outline-none', focusRing('capture-key', focusedSettingId)]">
    <InventoryKeySection :current="inventoryKey" :fallback="defaultInventoryKey" @save="emit('inventory-key', $event)" />
  </div>
</template>
