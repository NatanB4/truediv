<script setup>
import { computed } from 'vue';
import { t } from '../../i18n/index.js';

import { ref, useId } from 'vue';
import PriceStatus from '../PriceStatus.vue';
import PriceReliabilityActions from '../PriceReliabilityActions.vue';
import { handleRadioKey } from './radioNav.js';

const props = defineProps({
  priceSource: { type: String, default: 'ninja' },
  prices: { type: Object, default: null },
  priceResult: { type: Object, default: null },
  focusedSettingId: { type: String, default: null },
});

const emit = defineEmits(['price-source', 'refresh-prices']);

const SOURCES = computed(() => [
  ['ninja', 'poe.ninja'],
  ['community', t('settings.pricesSection.community')],
]);

const sourceId = useId();
const radios = ref(null);
const focusRing = (id) => (props.focusedSettingId === id ? '!ring-2 !ring-white transition-shadow' : '');
</script>

<template>
  <section
    data-setting-id="prices-source"
    tabindex="-1"
    :class="['surface-l1 rounded-2xl p-5 flex flex-col gap-3.5 focus:outline-none', focusRing('prices-source')]"
  >
    <div :id="sourceId" class="label">{{ t('settings.pricesSection.priceSource') }}</div>
    <div class="flex items-center gap-4">
      <div
        ref="radios"
        class="flex gap-2 shrink-0"
        role="radiogroup"
        :aria-labelledby="sourceId"
        @keydown="
          handleRadioKey(
            $event,
            SOURCES.map(([k]) => k),
            priceSource,
            (v) => emit('price-source', v),
            radios,
          )
        "
      >
        <button
          v-for="[id, label] in SOURCES"
          :key="id"
          type="button"
          role="radio"
          :aria-checked="priceSource === id"
          :tabindex="priceSource === id ? 0 : -1"
          :class="[
            'h-8 px-4 rounded-full text-xs font-medium transition-colors',
            priceSource === id ? 'bg-[#f4f4f5] text-[#09090b]' : 'bg-[#18181c] ring-1 ring-white/[0.08] text-[#a1a1aa] hover:ring-white/20',
          ]"
          @click="emit('price-source', id)"
        >
          {{ label }}
        </button>
      </div>
      <p class="flex-1 min-w-0 text-[11px] leading-snug text-[#a1a1aa]">
        {{ t('settings.pricesSection.communityPricingAdjustsPoeNinjaUser') }}
      </p>
    </div>
  </section>
  <div class="divider-h"></div>
  <div data-setting-id="prices-status" tabindex="-1" :class="['surface-l1 rounded-2xl p-4 focus:outline-none', focusRing('prices-status')]">
    <PriceStatus :prices="prices" :result="priceResult" @refresh="emit('refresh-prices')" />
  </div>
  <PriceReliabilityActions manage class="surface-l1 rounded-2xl p-4" />
</template>
