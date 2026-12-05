<script setup>
import { useId } from 'vue';

const model = defineModel({ type: [Number, String], default: '' });
const errorId = useId();
defineProps({
  label: { type: String, required: true },
  min: { type: Number, required: true },
  max: { type: Number, required: true },
  inputClass: { type: String, required: true },
  error: { type: String, default: '' },
});
defineEmits(['invalid']);
</script>

<template>
  <label class="flex flex-col gap-1">
    <span class="label">{{ label }}</span>
    <input
      v-model.number="model"
      type="number"
      required
      :min="min"
      :max="max"
      step="any"
      :class="inputClass"
      :aria-invalid="!!error || undefined"
      :aria-describedby="error ? errorId : undefined"
      @invalid.prevent="$emit('invalid')"
    />
    <span v-if="error" :id="errorId" class="text-[11px] text-amber-200" role="alert">{{ error }}</span>
  </label>
</template>
