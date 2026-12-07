<script setup>
import { isSingular, t } from '../i18n/index.js';

import { computed, inject, nextTick, ref, watch } from 'vue';
import { XMarkIcon } from '@heroicons/vue/24/outline';
import { ChevronRightIcon, ExclamationTriangleIcon, NoSymbolIcon, UserGroupIcon } from '@heroicons/vue/16/solid';
import { isCommunity } from '../prices.js';
import { hasUncertainPrice, isUnpriced, partMark, priceWarningText, recordTitle, totalText, unitText, unpricedItems, unpricedText } from '../quotes.js';
import { div, writable, percent } from '../format.js';
import { distribution } from './categories.js';
import { itemLabel, UNIDENTIFIED_UNIQUE } from '../itemLabels.js';
import ExcludedLoot from './ExcludedLoot.vue';
import { ENGINE_WAIT } from '../engineTexts.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
const props = defineProps({
  items: { type: Array, default: () => [] },
  // Items removed ("not a drop") from the selected map, so they can be restored after the notice disappears.
  excluded: { type: Array, default: () => [] },
  title: { type: String, default: '' },
  selected: Boolean,
  icon: { type: String, default: null },
  openId: { type: String, default: null },
  // Data on its way: the body says "Loading…" instead of "no loot", and the total is hidden.
  loading: Boolean,
  // Loot from one map: each item gets "Not a drop" (trade, purchase, or something from the stash).
  canExclude: Boolean,
  // Item brought back with "Undo": focus goes to its card when it reappears.
  focusId: { type: String, default: null },
});
const emit = defineEmits(['clear', 'select', 'not-drop', 'focused', 'identify', 'restore']);
// Unique the reader could not reliably name (truediv/contracts.py): no value until the player chooses the name.
// With a map selected the card opens the chooser. For the whole period the badge says to open the map.
const unnamed = (item) => item.id === UNIDENTIFIED_UNIQUE;
const canName = (item) => unnamed(item) && props.canExclude;
function open(item) {
  if (canName(item)) emit('identify', item);
  else emit('select', item);
}
const cardTitle = (item) => {
  if (canName(item)) return t('dashboard.lootPanel.chooseNameUnique');
  if (unnamed(item)) return t('dashboard.lootPanel.openMapMapsTabChooseUnique');
  return t('dashboard.lootPanel.seePriceSourceSuggestPrice');
};
// Simple confirmation on the card itself: the first click asks, the second removes the item from loot.
const confirming = ref(null);
const confirmButton = ref(null);
async function askNotDrop(item) {
  confirming.value = item.id;
  await nextTick();
  confirmButton.value?.[0]?.focus();
}
function cancelNotDrop(item) {
  confirming.value = null;
  nextTick(() => document.querySelector(`[data-not-drop="${CSS.escape(item.id)}"]`)?.focus());
}
// After "Remove", focus moves to the next card (or the previous one). With no cards, it moves to
// "View full period". That way keyboard navigation does not restart at the top of the page.
let focusAfterRemoval = null;
const clearButton = ref(null);
function confirmNotDrop(item) {
  const index = props.items.findIndex((row) => row.id === item.id);
  const neighbor = props.items[index + 1] || props.items[index - 1];
  focusAfterRemoval = { removed: item.id, next: neighbor?.id ?? null };
  confirming.value = null;
  emit('not-drop', item);
}
// Also when only the focus request changes (unique chosen: its card arrives before the focus request).
watch([() => props.items, () => props.focusId], async ([items]) => {
  if (confirming.value && !items.some((item) => item.id === confirming.value)) confirming.value = null;
  await nextTick();
  if (focusAfterRemoval && !items.some((item) => item.id === focusAfterRemoval.removed)) {
    const target = focusAfterRemoval.next && cards.get(focusAfterRemoval.next);
    focusAfterRemoval = null;
    (target || clearButton.value)?.focus({ preventScroll: true });
  }
  if (props.focusId && cards.get(props.focusId)) {
    cards.get(props.focusId).focus({ preventScroll: true });
    emit('focused');
  }
});

const total = computed(() => props.items.reduce((sum, item) => sum + item.total, 0));
const groups = computed(() => distribution(props.items));
const hover = ref(null);
const pct = (share) => (writable(share) ? percent(share, 1) : '—');
const anyCommunity = computed(() => props.items.some(isCommunity));
// Unpriced items are excluded from the total (they do not count as 0). The list says how many.
const unpricedNote = computed(() => {
  const unnamedCount = props.items.filter(unnamed).reduce((sum, item) => sum + item.quantity, 0);
  const priced = unpricedText(unpricedItems(props.items.filter((item) => !unnamed(item))));
  const pieces = unnamedCount
    ? t('dashboard.lootPanel.excludedTotal', { unnamedCount, value2: isSingular(unnamedCount) ? t('common.unnamedUnique') : t('common.unnamedUniques') })
    : '';
  return [priced, pieces].filter(Boolean).join(' · ');
});

// The open card stays visible beside the item panel.
const cards = new Map();
const setCard = (id) => (el) => (el ? cards.set(id, el) : cards.delete(id));
watch(
  () => props.openId,
  async (id) => {
    if (!id) return;
    await nextTick();
    setTimeout(() => cards.get(id)?.scrollIntoView({ block: 'nearest' }), 200);
  },
);
</script>

<template>
  <section class="@container flex flex-col min-h-0 rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02]">
    <header class="flex items-center justify-between pl-4 pr-4 h-11 border-b border-white/[0.06]">
      <div class="flex items-center gap-2 min-w-0">
        <h2 class="text-[14px] font-semibold text-slate-100">{{ t('dashboard.lootPanel.loot') }}</h2>
        <span class="text-[12px] text-slate-300 truncate">{{ title || t('dashboard.lootPanel.period') }}</span>
        <button
          v-if="selected"
          ref="clearButton"
          class="w-6 h-6 rounded-md flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10"
          :title="t('dashboard.lootPanel.viewWholePeriod')"
          :aria-label="t('dashboard.lootPanel.viewWholePeriod')"
          @click="$emit('clear')"
        >
          <XMarkIcon class="w-3.5 h-3.5" />
        </button>
      </div>
      <span class="flex items-center gap-1 font-mono text-[13px] text-emerald-300">
        {{ loading ? '—' : div(total) }}<img v-if="icon" :src="icon" alt="div" class="w-[15px] h-[15px] object-contain translate-y-px" />
      </span>
    </header>
    <ExcludedLoot v-if="selected" :items="excluded" @restore="emit('restore', $event)" />

    <div v-if="groups.length" class="px-4 pt-3 pb-2">
      <div class="relative flex h-2 gap-0.5" @mouseleave="hover = null">
        <div
          v-for="group in groups"
          :key="group.id"
          class="h-full first:rounded-l last:rounded-r cursor-default transition-opacity"
          :style="{ width: `${(group.share * 100).toFixed(1)}%`, background: group.color, opacity: hover && hover !== group ? 0.45 : 1 }"
          @mouseenter="hover = group"
        ></div>
        <div
          v-if="hover"
          class="pointer-events-none absolute -top-9 left-1/2 -translate-x-1/2 px-2 py-1 rounded bg-black/90 ring-1 ring-white/10 text-[11px] whitespace-nowrap z-10"
        >
          <span class="text-slate-300">{{ hover.name }}</span>
          <span class="ml-2 font-mono text-slate-100">{{ t('dashboard.lootPanel.div', { value1: div(hover.value), value2: pct(hover.share) }) }}</span>
        </div>
      </div>
      <div class="flex flex-wrap gap-x-3 gap-y-1 mt-2">
        <span v-for="group in groups" :key="group.id" class="flex items-center gap-1 text-[11px] text-slate-300">
          <span class="w-2 h-2 rounded-sm" :style="{ background: group.color }"></span>
          {{ group.name }} <span class="font-mono text-slate-300">{{ pct(group.share) }}</span>
        </span>
      </div>
    </div>

    <div v-if="items.length" class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-4 pt-1 pb-2 text-[11px] text-slate-300">
      <span class="min-w-0 flex-[1_1_12rem] break-words">{{ t('dashboard.lootPanel.clickItemSeePriceSourceSuggest') }}</span>
      <span v-if="unpricedNote" class="text-amber-200" role="status">{{ unpricedNote }}</span>
      <span v-else-if="anyCommunity" class="flex items-center gap-1">
        <UserGroupIcon class="w-2.5 h-2.5 text-sky-300/70" />{{ t('dashboard.lootPanel.communityPrice') }}
      </span>
    </div>
    <div class="flex-1 overflow-y-auto min-h-0 p-3 scroll-py-3 scroll-fade">
      <div class="grid grid-cols-1 gap-2 @min-[25rem]:grid-cols-2">
        <div v-for="item in items" :key="item.id" class="relative flex min-w-0 group/card">
          <div
            v-if="confirming === item.id"
            class="w-full min-h-[52px] flex flex-wrap items-center justify-between gap-x-2 gap-y-1 py-2 pl-3 pr-2 rounded-lg ring-1 ring-rose-400/40 bg-rose-500/[0.08] text-[12px]"
            role="group"
            :aria-label="t('dashboard.lootPanel.removeMapSLoot', { name: itemLabel(item) })"
            data-not-drop-confirm
            @keydown.esc.stop.prevent="cancelNotDrop(item)"
          >
            <!-- 126 px basis: on a narrow card (below ~260 px), text takes the row and buttons move down. -->
            <span class="min-w-0 flex-[1_1_126px] flex flex-col">
              <span class="text-[12px] text-slate-100">{{ t('dashboard.lootPanel.drop') }}</span>
              <span class="text-[11px] leading-tight text-slate-300">{{ t('dashboard.lootPanel.removesItemMapSLoot') }}</span>
            </span>
            <span class="ml-auto flex gap-1 shrink-0">
              <button
                ref="confirmButton"
                type="button"
                class="h-7 px-2 rounded-md font-medium bg-rose-500/20 text-rose-200 hover:bg-rose-500/30"
                @click="confirmNotDrop(item)"
              >
                {{ t('dashboard.lootPanel.remove') }}
              </button>
              <button type="button" class="h-7 px-2 rounded-md text-slate-300 hover:text-white hover:bg-white/10" @click="cancelNotDrop(item)">
                {{ t('dashboard.backupsSection.cancel') }}
              </button>
            </span>
          </div>
          <button
            v-else
            :ref="setCard(item.id)"
            data-item-row
            type="button"
            :class="[
              'group w-full min-w-0 flex items-start gap-2 py-2 pl-2 rounded-lg text-left ring-1 cursor-pointer transition-colors',
              canExclude ? 'pr-9' : 'pr-2',
              item.id === openId ? 'bg-gold/[0.08] ring-gold/50' : 'bg-white/[0.03] ring-white/[0.05] hover:bg-white/[0.08] hover:ring-white/20',
            ]"
            :aria-current="item.id === openId ? 'true' : undefined"
            :title="cardTitle(item)"
            @click="open(item)"
          >
            <div class="relative w-9 h-9 rounded-md bg-black/30 ring-1 ring-white/10 flex items-center justify-center shrink-0">
              <img v-if="item.icon" :src="item.icon" :alt="itemLabel(item)" class="w-7 h-7 object-contain" />
              <span v-else class="text-[13px] font-semibold text-slate-400" aria-hidden="true">?</span>
              <span class="absolute -bottom-1 -right-1 px-1 rounded bg-black/90 font-mono text-[11px] leading-[14px] text-slate-200">{{ item.quantity }}</span>
            </div>
            <div class="min-w-0 flex-1">
              <div class="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 min-w-0">
                <span class="min-w-0 line-clamp-2 wrap-anywhere text-[12px] text-slate-100" :title="itemLabel(item)">{{ itemLabel(item) }}</span>
                <span
                  v-if="unnamed(item)"
                  :class="[
                    'max-w-full wrap-anywhere px-1.5 rounded text-[11px] leading-[16px] font-medium',
                    canExclude ? 'bg-gold/90 text-ink group-hover:bg-gold' : 'bg-white/10 text-slate-300',
                  ]"
                  >{{ canExclude ? t('common.choose') : t('dashboard.lootPanel.unnamed') }}</span
                >
              </div>
              <div class="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5 font-mono text-[11px]">
                <span class="min-w-0 wrap-anywhere" :class="isUnpriced(item) ? 'text-slate-400' : 'text-emerald-300 font-semibold'">{{
                  totalText(item, div)
                }}</span>
                <span v-if="!unnamed(item)" class="ml-auto flex min-w-0 flex-wrap items-baseline justify-end gap-x-2">
                  <span
                    :class="['flex min-w-0 items-center gap-1 wrap-anywhere', isUnpriced(item) || partMark(item) ? 'text-amber-200' : 'text-slate-300']"
                    :title="recordTitle(item, div)"
                  >
                    <span v-if="isCommunity(item)" class="flex shrink-0" :title="t('dashboard.lootPanel.communityPrice2')">
                      <UserGroupIcon class="w-2.5 h-2.5 text-sky-300/70" :aria-label="t('dashboard.lootPanel.communityPrice2')" />
                    </span>
                    {{ partMark(item) || unitText(item, div) }}
                  </span>
                  <span
                    v-if="hasUncertainPrice(item)"
                    class="inline-flex min-w-0 items-center gap-1 wrap-anywhere font-sans text-amber-200"
                    :title="priceWarningText(item)"
                  >
                    <ExclamationTriangleIcon class="w-3 h-3 shrink-0" aria-hidden="true" />
                    {{ t('dashboard.maps.review.uncertainPrice') }}
                  </span>
                </span>
              </div>
            </div>
            <ChevronRightIcon
              :class="[
                'w-3.5 h-3.5 shrink-0 self-center transition-opacity',
                item.id === openId ? 'text-gold opacity-100' : 'text-slate-400 opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100',
              ]"
              aria-hidden="true"
            />
          </button>
          <button
            v-if="canExclude && confirming !== item.id"
            type="button"
            :data-not-drop="item.id"
            class="absolute top-1/2 -translate-y-1/2 right-1.5 w-7 h-7 rounded-md flex items-center justify-center text-slate-400 hover:text-rose-200 hover:bg-rose-500/20 opacity-60 group-hover/card:opacity-100 focus-visible:opacity-100"
            :aria-label="t('dashboard.lootPanel.drop2', { name: itemLabel(item) })"
            :title="t('dashboard.lootPanel.dropTradePurchaseItemStash')"
            @click="askNotDrop(item)"
          >
            <NoSymbolIcon class="w-4 h-4" aria-hidden="true" />
          </button>
        </div>
      </div>
      <div v-if="!items.length" class="py-16 text-center text-[13px] text-slate-300">
        {{ loading ? waitText(t('dashboard.lootPanel.loading')) : t('dashboard.lootPanel.lootRecorded') }}
      </div>
    </div>
  </section>
</template>
