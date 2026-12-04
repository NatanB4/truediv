<script setup>
import { ref, watch } from 'vue';

const props = defineProps({
  checked: Boolean,
  labelledBy: { type: String, default: undefined },
  describedBy: { type: String, default: undefined },
  label: { type: String, default: undefined },
  disabled: Boolean,
});

const emit = defineEmits(['toggle']);
const touched = ref(false);

// Animate after an actual state change, including when the preference comes from another window.
watch(
  () => props.checked,
  () => {
    touched.value = true;
  },
  { flush: 'sync' },
);

function onClick() {
  if (props.disabled) return;
  emit('toggle', !props.checked);
}
</script>

<template>
  <button
    type="button"
    role="switch"
    :aria-checked="checked"
    :aria-labelledby="labelledBy"
    :aria-describedby="describedBy"
    :aria-label="labelledBy ? undefined : label"
    :disabled="disabled"
    :data-on="checked"
    :class="['t-toggle shrink-0 w-10 h-6 rounded-full p-0.5 flex items-center', touched && 'is-init', checked ? 'bg-white' : 'bg-[#222228]']"
    @click="onClick"
  >
    <span :class="['t-toggle-thumb block w-5 h-5 rounded-full', checked ? 'bg-[#09090b]' : 'bg-[#a1a1aa]']"></span>
  </button>
</template>
