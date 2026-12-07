<script setup>
import { itemLabel } from '../itemLabels.js';
import { engineMessageText } from '../engineTexts.js';
import { t } from '../i18n/index.js';

import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { UserGroupIcon } from '@heroicons/vue/16/solid';
import { div, number } from '../format.js';
import { RANGE_SOURCE_TEXT, hasRange, votesText } from '../prices.js';
import { isUnpriced, partlyUnpriced, quoteLines } from '../quotes.js';
import Drawer from './Drawer.vue';
import PriceReliabilityActions from './PriceReliabilityActions.vue';
import { pill } from './ui.js';

const props = defineProps({
  item: { type: Object, required: true },
  result: { type: Object, default: null },
  pushed: Boolean,
});
const emit = defineEmits(['close', 'suggest']);

const MAX_PRICE = 100_000; // Same limit as the engine and server.
const DECIMAL = /^\d+([.,]\d+)?$/;

// A price typed but not submitted is saved per item while the window is open:
// closing the panel (outside click, Esc) does not silently lose the vote.
const DRAFTS = 'truediv.priceDrafts';
const drafts = () => {
  try {
    return JSON.parse(sessionStorage.getItem(DRAFTS) || '{}');
  } catch {
    return {};
  }
};
function saveDraft(id, value) {
  const all = drafts();
  if (String(value).trim()) all[id] = value;
  else delete all[id];
  sessionStorage.setItem(DRAFTS, JSON.stringify(all));
}
const price = ref(drafts()[props.item.id] || '');
watch(price, (value) => saveDraft(props.item.id, value));
const kind = ref('estimate');
const sending = ref(false);
const invalid = ref('');
// M5 (UI abuse QA): with no response from the engine (stopped, restarting), submission does not get stuck on "Sending…".
const SEND_TIMEOUT_MS = 10000;
const timedOut = ref('');
let sendTimer = null;
function stopSending() {
  clearTimeout(sendTimer);
  sending.value = false;
}
onBeforeUnmount(() => clearTimeout(sendTimer));
const input = ref(null);

const feedback = computed(() => (props.result?.item_id === props.item.id ? props.result : null));
watch(feedback, (value) => {
  if (!value) return;
  stopSending();
  timedOut.value = ''; // The response arrived: the timeout notice does not remain alongside it.
  if (value.ok) price.value = '';
});
// Switching items brings back that item's draft (or nothing) and returns focus to the price field.
watch(
  () => props.item.id,
  (id) => {
    price.value = drafts()[id] || '';
    invalid.value = '';
    timedOut.value = '';
    stopSending();
    input.value?.focus({ preventScroll: true });
  },
);

// Loot value is what was recorded at the time of the reading (W7): price, source, price date, and Ex/Div rate for
// each batch. Current prices appear separately, only for comparison and price suggestions.
const unpriced = computed(() => isUnpriced(props.item));
// Unique pending confirmation (the reader was unsure of the name): unpriced until the player chooses the name in the map.
const unidentified = computed(() => props.item.id === 'unique_unidentified');
const partial = computed(() => partlyUnpriced(props.item));
const MAX_LINES = 6; // A period's total can have many prices. Show the first few and say how many are left.
const lines = computed(() => quoteLines(props.item, div));
const rangePos = computed(() => {
  const { low, mid, high } = props.item;
  if (mid < low || mid > high) return null;
  const span = high - low;
  return span > 0 ? `${(((mid - low) / span) * 100).toFixed(1)}%` : '50%';
});

function submit() {
  if (sending.value) return;
  const text = String(price.value).trim();
  const value = DECIMAL.test(text) ? Number(text.replace(',', '.')) : NaN;
  if (!Number.isFinite(value) || value <= 0 || value > MAX_PRICE) {
    invalid.value = t('dashboard.itemDetail.enterPriceDivineGreaterThanZero', { value1: number(MAX_PRICE) });
    return;
  }
  invalid.value = '';
  timedOut.value = '';
  sending.value = true;
  sendTimer = setTimeout(() => {
    sending.value = false;
    timedOut.value = t('dashboard.itemDetail.engineDidnTRespondCheckNotice');
  }, SEND_TIMEOUT_MS);
  emit('suggest', { item_id: props.item.id, price: value, kind: kind.value });
}
</script>

<template>
  <Drawer :title="itemLabel(item)" :pushed="pushed" @close="emit('close')">
    <template #lead>
      <div class="w-7 h-7 rounded-md bg-black/30 ring-1 ring-white/10 flex items-center justify-center shrink-0">
        <img v-if="item.icon" :src="item.icon" alt="" class="w-5 h-5 object-contain" />
      </div>
    </template>

    <section class="flex flex-col gap-1">
      <div class="flex items-baseline gap-2">
        <span v-if="unidentified" class="num-display text-[20px] leading-7 text-amber-200">{{ t('dashboard.itemDetail.unnamed') }}</span>
        <span v-else-if="unpriced" class="num-display text-[20px] leading-7 text-amber-200">{{ t('dashboard.itemDetail.price') }}</span>
        <template v-else>
          <span class="num-display text-[24px] leading-7 text-slate-100">{{ div(item.unit) }}</span>
          <span class="text-[12px] text-slate-300">{{ t('dashboard.itemDetail.divUnit') }}</span>
        </template>
      </div>
      <span v-if="unidentified" class="text-[12px] text-amber-200">
        {{ t('dashboard.itemDetail.openMapMapsTabClickChoose') }}
      </span>
      <span v-else-if="unpriced" class="text-[12px] text-slate-300">
        {{ t('dashboard.itemDetail.lootExcludedTotalPriceDoesMean', { quantity: item.quantity }) }}
      </span>
      <span v-else class="text-[12px] text-slate-300">
        {{ t('dashboard.itemDetail.lootDiv', { quantity: item.quantity, value2: div(item.total) })
        }}<template v-if="partial"> {{ t('dashboard.itemDetail.excludedTotal', { partial }) }}</template>
      </span>
      <div v-if="hasRange(item)" class="mt-2 flex flex-col gap-1">
        <div class="relative h-2 rounded-full bg-white/[0.06]">
          <span class="absolute inset-y-0 left-0 right-0 rounded-full bg-sky-400/40"></span>
          <span v-if="rangePos !== null" class="absolute -top-1 w-0.5 h-4 -ml-px rounded-full bg-slate-100" :style="{ left: rangePos }"></span>
        </div>
        <div class="flex justify-between font-mono text-[11px] text-slate-300 tabular-nums">
          <span>{{ t('dashboard.itemDetail.low', { value1: div(item.low) }) }}</span><span class="text-slate-200">{{
            t('dashboard.itemDetail.mid', { value1: div(item.mid) })
          }}</span
          ><span>{{ t('dashboard.itemDetail.high', { value1: div(item.high) }) }}</span>
        </div>
        <span v-if="RANGE_SOURCE_TEXT[item.range_source]" class="text-[11px] text-slate-300">{{ RANGE_SOURCE_TEXT[item.range_source] }}</span>
      </div>
    </section>

    <PriceReliabilityActions :item="item" />

    <section class="flex flex-col gap-2" data-record>
      <span class="label">{{ t('dashboard.itemDetail.valueSavedLoot') }}</span>
      <template v-if="lines.length">
        <ul class="flex flex-col gap-2">
          <li v-for="(line, index) in lines.slice(0, MAX_LINES)" :key="index" class="flex flex-col">
            <span class="flex items-baseline justify-between gap-3 font-mono tabular-nums text-[12px]">
              <span class="text-slate-300">{{ line.quantity }} ×</span>
              <span :class="line.priced ? 'text-slate-100' : 'text-amber-200'">{{ line.value }}</span>
            </span>
            <span class="text-[11px] text-slate-300">{{ line.detail }}</span>
          </li>
        </ul>
        <span v-if="lines.length > MAX_LINES" class="text-[11px] text-slate-300">{{
          t('dashboard.itemDetail.moreQuotesOtherMaps', { value1: lines.length - MAX_LINES })
        }}</span>
        <span class="text-[11px] text-slate-300">{{
          unpriced ? t('dashboard.itemDetail.priceAvailableInventoryCapturedAnyLater') : t('dashboard.itemDetail.valueInventoryCapturedDoesnTChange')
        }}</span>
      </template>
      <span v-else class="text-[12px] text-slate-300">
        {{ t('dashboard.itemDetail.priceSourceRecordedLootPredatesSaving') }}
      </span>
    </section>

    <section v-if="!unidentified" class="flex flex-col gap-2">
      <span class="label">{{ t('dashboard.itemDetail.currentPricesDivPerUnit') }}</span>
      <span class="-mt-1 mb-1 text-[12px] text-slate-300">{{ t('dashboard.itemDetail.comparingSuggestingPricesTheyDoChange') }}</span>
      <div class="flex items-baseline justify-between gap-3">
        <span class="text-slate-200">poe.ninja</span>
        <span class="font-mono tabular-nums text-slate-100">{{ item.ninja_divine != null ? div(item.ninja_divine) : t('dashboard.itemDetail.price') }}</span>
      </div>
      <div class="flex items-baseline justify-between gap-3">
        <span class="flex items-center gap-1 text-slate-200">
          <UserGroupIcon class="w-3 h-3 text-sky-300/80" />{{ t('dashboard.itemDetail.community') }}
          <span class="ml-2 text-[11px] text-slate-300">{{ votesText(item.votes) }}</span>
        </span>
        <span class="font-mono tabular-nums text-slate-100">{{ item.community_divine != null ? div(item.community_divine) : '—' }}</span>
      </div>
    </section>

    <form v-if="!unidentified" class="flex flex-col gap-3" @submit.prevent="submit">
      <span class="label">{{ t('dashboard.itemDetail.suggestPrice') }}</span>
      <div class="flex gap-2">
        <button type="button" :class="pill(kind === 'estimate')" :aria-pressed="kind === 'estimate'" @click="kind = 'estimate'">
          {{ t('dashboard.itemDetail.estimatedValue') }}
        </button>
        <button type="button" :class="pill(kind === 'sold')" :aria-pressed="kind === 'sold'" @click="kind = 'sold'">
          {{ t('dashboard.itemDetail.sold') }}
        </button>
      </div>
      <div class="flex items-center gap-2">
        <input
          ref="input"
          :data-autofocus="item.price_reliability?.length ? undefined : ''"
          v-model="price"
          type="text"
          inputmode="decimal"
          :placeholder="t('dashboard.itemDetail.eG')"
          :aria-label="t('dashboard.itemDetail.priceDivinePerUnit')"
          class="w-28 h-8 px-3 rounded-md bg-black/40 ring-1 ring-white/10 focus:ring-gold/50 outline-none font-mono text-[13px]"
        />
        <span class="text-slate-300">{{ t('dashboard.itemDetail.divPerUnit') }}</span>
      </div>
      <button
        type="submit"
        :disabled="sending"
        class="self-start h-8 px-4 rounded-md bg-gold/20 text-gold hover:bg-gold/30 disabled:opacity-50 text-[13px] font-medium"
      >
        {{ sending ? t('dashboard.itemDetail.sending') : t('dashboard.itemDetail.submit') }}
      </button>
      <span v-if="invalid" class="text-[12px] text-rose-300">{{ invalid }}</span>
      <span v-else-if="timedOut" class="text-[12px] text-amber-300">{{ timedOut }}</span>
      <span v-else-if="feedback" :class="['text-[12px]', feedback.ok ? 'text-emerald-300' : 'text-amber-300']">
        {{ engineMessageText(feedback) }}
        <span v-if="feedback.ok" class="block mt-1 text-[11px] text-slate-300">
          {{ t('dashboard.itemDetail.communityPricingUsesMedianLeastVotes') }}
        </span>
      </span>
      <span class="text-[12px] text-slate-300">{{ t('dashboard.itemDetail.priceItemLeagueRandomCodeInstallation') }}</span>
    </form>
  </Drawer>
</template>
