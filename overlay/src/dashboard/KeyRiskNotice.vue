<script setup>
// Automatic-key warning section, always visible before the button that enables or disables it.
import { ExclamationTriangleIcon } from '@heroicons/vue/16/solid';
import { keyRiskText } from '../keyRisk.js';
</script>

<template>
  <p
    role="note"
    class="flex items-start gap-2 rounded-lg bg-amber-500/15 ring-1 ring-amber-400/40 px-3 py-2 text-[12px] leading-relaxed font-medium text-amber-100 whitespace-normal"
  >
    <ExclamationTriangleIcon class="mt-0.5 w-4 h-4 shrink-0 text-amber-300" aria-hidden="true" />
    <span>{{ keyRiskText() }}</span>
  </p>
</template>
