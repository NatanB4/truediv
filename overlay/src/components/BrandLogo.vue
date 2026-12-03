<script setup>
import breuMark from '../assets/breu-mark-v12.png';

defineProps({
  size: {
    type: String,
    default: 'md',
    validator: (v) => ['xs', 'sm', 'md', 'lg'].includes(v),
  },
  variant: {
    type: String,
    default: 'lockup',
    validator: (v) => ['lockup', 'mark', 'wordmark'].includes(v),
  },
});

const SIZES = {
  xs: { gap: 'gap-1.5', mark: 'w-4 h-4 -translate-y-[0.5px]', text: 'text-[13px]' },
  sm: { gap: 'gap-2', mark: 'w-5 h-5 -translate-y-px', text: 'text-[16px]' },
  md: { gap: 'gap-2.5', mark: 'w-6 h-6 -translate-y-px', text: 'text-[19px]' },
  lg: { gap: 'gap-3.5', mark: 'w-9 h-9 -translate-y-[1.5px]', text: 'text-[28px]' },
};
</script>

<template>
  <span :class="['inline-flex items-center select-none leading-none', variant === 'lockup' && SIZES[size].gap]" aria-label="TrueDiv">
    <img
      v-if="variant !== 'wordmark'"
      :src="breuMark"
      alt=""
      aria-hidden="true"
      :class="['block shrink-0 object-contain', SIZES[size].mark]"
      style="image-rendering: pixelated"
    />
    <span v-if="variant !== 'mark'" :class="['font-pixel font-normal tracking-[0.02em] text-white leading-none', SIZES[size].text]"> TrueDiv </span>
  </span>
</template>
