<script setup>
import { computed, inject } from 'vue';
import { ENGINE_WAIT } from '../engineTexts.js';
import { number } from '../format.js';
import { t } from '../i18n/index.js';
import { itemLabel } from '../itemLabels.js';
import { SOURCE_LABEL } from '../quotes.js';
import { confirmationKey, PRICE_RELIABILITY } from './priceReliability.js';

const props = defineProps({
  item: { type: Object, default: null },
  manage: Boolean,
});
const reliability = inject(PRICE_RELIABILITY, null);
const waitText = inject(ENGINE_WAIT, (loading) => loading);
const checking = computed(() => {
  const pending = reliability?.write.pending;
  return pending?.checking && (props.manage || pending.item_id === props.item?.id);
});
const entries = computed(() => {
  if (props.manage) return reliability?.entries.value?.map((entry) => ({ ...entry, confirmed: true })) ?? null;
  const saved = reliability?.entries.value;
  return (props.item?.price_reliability || []).map((entry) => {
    const target = { ...entry, item_id: props.item.id };
    const confirmation = saved?.find((row) => confirmationKey(row) === confirmationKey(target));
    return { ...target, confirmed: saved ? Boolean(confirmation) : entry.confirmed, active: saved ? confirmation?.active : entry.active };
  });
});
const amount = (value) => number(value, { maximumSignificantDigits: 21 });
</script>

<template>
  <section v-if="reliability && (manage || entries?.length || checking)" class="flex flex-col gap-2" :aria-label="t('dashboard.priceReliability.heading')">
    <h3 class="label">{{ t('dashboard.priceReliability.heading') }}</h3>
    <p class="text-[12px] text-slate-300">{{ t('dashboard.priceReliability.scope') }}</p>
    <p v-if="checking" class="text-[12px] text-amber-200" role="status">{{ t('dashboard.priceReliability.checking') }}</p>
    <p v-if="entries === null" class="text-[12px] text-slate-300" role="status">{{ waitText(t('dashboard.priceReliability.loading')) }}</p>
    <p v-else-if="!entries.length" class="text-[12px] text-slate-300">{{ t('dashboard.priceReliability.empty') }}</p>
    <ul v-else class="flex flex-col gap-2">
      <li v-for="entry in entries" :key="confirmationKey(entry)" class="flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-lg bg-white/[0.04] p-2.5">
        <div class="min-w-0 flex-1 basis-28 wrap-anywhere text-[12px] text-slate-200">
          <div v-if="manage" class="font-medium">{{ itemLabel(entry) }}</div>
          <div>{{ entry.league }} · {{ SOURCE_LABEL[entry.source] }} · {{ amount(entry.unit) }} {{ t('dashboard.itemDetail.divUnit') }}</div>
          <div v-if="entry.active === false" class="text-amber-200">{{ t('dashboard.priceReliability.suspended') }}</div>
          <div v-else-if="entry.confirmed && !manage" class="text-emerald-300" role="status">{{ t('dashboard.priceReliability.confirmed') }}</div>
        </div>
        <button
          type="button"
          :disabled="reliability.write.pending !== null"
          class="min-h-8 max-w-full rounded-md px-3 py-1.5 text-[12px] font-medium bg-gold/20 text-gold hover:bg-gold/30 focus-visible:outline-2 focus-visible:outline-gold disabled:opacity-50"
          @click="reliability.change(entry)"
        >
          {{
            t(
              reliability.write.pending?.key === confirmationKey(entry) && !checking
                ? 'dashboard.priceReliability.saving'
                : entry.confirmed
                  ? 'dashboard.priceReliability.undo'
                  : 'dashboard.priceReliability.confirm',
            )
          }}
        </button>
        <p v-if="reliability.write.failed === confirmationKey(entry)" class="basis-full text-[12px] text-rose-300" role="alert">
          {{ t('dashboard.priceReliability.failed') }}
        </p>
      </li>
    </ul>
  </section>
</template>
