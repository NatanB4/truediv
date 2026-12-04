<script setup>
import { t } from '../i18n/index.js';

import { computed } from 'vue';
import { confidenceTitle, prefixOf, suffixOf } from '../confidence.js';

// Número de lucro com a marca de confiança: "~" antes da estimativa e "?" depois do
// incompleto. O lucro incompleto nunca aparece como se fosse exato.
const props = defineProps({
  confidence: { type: Object, default: null },
  // Tamanho do "?": legível em número pequeno (mín. 12 px); número grande pode pedir menor.
  markSize: { type: String, default: 'max(12px, 0.75em)' },
});
const prefix = computed(() => prefixOf(props.confidence));
const suffix = computed(() => suffixOf(props.confidence));
const title = computed(() => (prefix.value || suffix.value ? confidenceTitle(props.confidence) : ''));
const spoken = computed(() => (prefix.value ? t('overlay.coverage.approximateSpeech') : ''));
</script>

<template>
  <span class="inline-flex items-baseline" :title="title || undefined">
    <span v-if="spoken" class="sr-only">{{ spoken }}</span>
    <span v-if="prefix" aria-hidden="true" class="mr-[0.04em] opacity-80">{{ prefix }}</span>
    <slot />
    <span v-if="suffix" class="ml-[2px] font-bold text-amber-300 leading-none" :style="{ fontSize: markSize }" aria-hidden="true">{{ suffix }}</span>
    <span v-if="suffix" class="sr-only">{{ t('overlay.coverage.incomplete') }}</span>
  </span>
</template>
