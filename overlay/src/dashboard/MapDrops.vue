<script setup>
import { isSingular, t } from '../i18n/index.js';

// What each map drops (F6): on the left, the maps in the period (most played first). On the right,
// drops for the selected map: how many maps the item appears in, how much drops when it appears, what it
// is worth per map, and its share of loot. Only items with 3 or more appearances (an item misread once
// does not become a "drop"). The rest is added to "Other items", and shares add up to 100% of the priced value.
import { computed, inject, ref, watch } from 'vue';
import { ChevronDownIcon } from '@heroicons/vue/16/solid';
import { prefixOf, suffixOf } from '../confidence.js';
import { div, number, fixed } from '../format.js';
import { hasUncertainPrice, priceWarningText } from '../quotes.js';
import { MIN_APPEARANCES } from './mapDrops.js';
import { outsideTexts } from './mapDropsOutside.js';
import { ENGINE_WAIT } from '../engineTexts.js';
import { unreadableLabel } from './unreadableRuns.js';
import { categoryLabel, itemLabel, UNIDENTIFIED_UNIQUE } from '../itemLabels.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
const props = defineProps({
  // Engine response (list of maps) or null while loading.
  maps: { type: Array, default: null },
  // Why the table is empty or smaller than history (mapDropsOutside.js): { empty: { title, detail }, note } or null.
  outside: { type: Object, default: null },
  hasUnreadable: Boolean,
});
defineEmits(['show-unreadable']);

const texts = computed(() => props.outside ?? outsideTexts({ maps: props.maps }));

const selected = ref(null);
watch(
  () => props.maps,
  (maps) => {
    if (maps && !maps.some((map) => map.area === selected.value)) selected.value = maps[0]?.area ?? null;
  },
  { immediate: true },
);
const map = computed(() => props.maps?.find((entry) => entry.area === selected.value) || null);

const SORTS = [
  {
    key: 'value_per_map',
    get label() {
      return t('dashboard.maps.drops.valuePerMap');
    },
  },
  {
    key: 'frequency',
    get label() {
      return t('dashboard.maps.drops.appears');
    },
  },
  {
    key: 'share',
    get label() {
      return t('dashboard.maps.drops.shareLoot');
    },
  },
];
const sort = ref('value_per_map');
const showShares = computed(() => map.value?.loot_per_map > 0);
// Keep the current sort while a new map table is loading.
watch(
  () => map.value && showShares.value,
  (visible) => {
    if (visible === false && sort.value === 'share') sort.value = 'value_per_map';
  },
);

function metric(item, key) {
  const value = item[key];
  return Number.isFinite(value) && (key === 'frequency' || hasQuotedUnits(item)) ? value : null;
}

function descending(a, b) {
  if (a === b) return 0;
  if (a === null) return 1;
  return b === null ? -1 : b - a;
}

const items = computed(() => {
  const key = sort.value;
  return [...(map.value?.items || [])].sort((a, b) => {
    const left = metric(a, key);
    const right = metric(b, key);
    return descending(left, right) || (left === null ? 0 : descending(metric(a, 'value_per_map'), metric(b, 'value_per_map')));
  });
});
const pct = (ratio) => {
  if (!Number.isFinite(ratio)) return UNKNOWN;
  const value = ratio * 100;
  return value > 0 && value < 1 ? '<1%' : `${Math.round(value)}%`;
};
const maxShare = computed(() => items.value.reduce((max, item) => Math.max(max, metric(item, 'share') ?? 0), 0.0001));
const columns = computed(() => [
  SORTS[1],
  { key: 'avg_quantity', label: t('dashboard.maps.drops.appears2') },
  SORTS[0],
  ...(showShares.value ? [SORTS[2]] : []),
]);

const APPROXIMATE = prefixOf({ level: 'approx' });
const UNKNOWN = suffixOf({ level: 'unknown' });
const hasUnpriced = (entry) => (entry.unpriced ?? entry.unpriced_runs ?? 0) > 0;
const estimatedPrefix = (entry) => (entry.estimated_runs > 0 ? APPROXIMATE : '');
const estimatedNote = (entry) => (entry.estimated_runs > 0 ? t('dashboard.maps.drops.estimatedStackCounts') : undefined);
const dropWarning = (entry) => [estimatedNote(entry), priceWarningText(entry)].filter(Boolean).join(' ') || undefined;
function hasQuotedUnits(entry, value = entry.value_per_map) {
  if (entry.quantity != null) return entry.quantity > entry.unpriced;
  // Response from an engine predating unit counts.
  return !hasUnpriced(entry) || value > 0;
}

function dropValue(entry, value = entry.value_per_map) {
  if (entry.quantity === 0) return `${estimatedPrefix(entry)}${div(0)}`;
  if (!Number.isFinite(value) || !hasQuotedUnits(entry, value)) return UNKNOWN;
  return `${hasUnpriced(entry) || hasUncertainPrice(entry) ? APPROXIMATE : estimatedPrefix(entry)}${div(value)}`;
}

const shareNote = computed(() => {
  const entry = map.value;
  if (!entry) return '';
  if (entry.quantity === 0) return t('dashboard.maps.drops.sharesBecauseDropsRecorded');
  const coverage =
    entry.quantity != null && hasUnpriced(entry)
      ? t('dashboard.maps.drops.pricedUnits', { priced: number(entry.quantity - entry.unpriced), total: number(entry.quantity) })
      : '';
  if (!showShares.value) {
    if (entry.quantity == null) return t('dashboard.maps.drops.sharesBecausePricedValueAvailableSplit');
    return hasQuotedUnits(entry, entry.loot_per_map)
      ? t('dashboard.maps.drops.sharesBecausePricedValueZero', { coverage })
      : t('dashboard.maps.drops.sharesBecauseUnitsPrices');
  }
  if (!hasUnpriced(entry)) return '';
  if (!coverage) return t('dashboard.maps.drops.sharesBasedPricedValueTotalNumber');
  return t('dashboard.maps.drops.sharesPricedValue', { coverage });
});

// ↑↓ keys in the map list, like a selection list.
function onKey(event) {
  if (!props.maps?.length || !['ArrowDown', 'ArrowUp'].includes(event.key)) return;
  event.preventDefault();
  const index = props.maps.findIndex((entry) => entry.area === selected.value);
  const next = props.maps[(index + (event.key === 'ArrowDown' ? 1 : -1) + props.maps.length) % props.maps.length];
  selected.value = next.area;
  event.currentTarget.querySelector(`[data-area="${next.area}"]`)?.focus();
}
const rowLayout = computed(() => [
  'grid gap-x-3 items-center',
  showShares.value
    ? 'grid-cols-[minmax(150px,1.6fr)_minmax(128px,1.2fr)_88px_120px_minmax(100px,0.9fr)]'
    : 'grid-cols-[minmax(150px,1.6fr)_minmax(128px,1.2fr)_88px_120px]',
]);
const plural = (n) => `${n} ${isSingular(n) ? t('common.map') : t('common.maps')}`;
// Levels seen for the map (same reading as F4): "level 79" or "levels 79–80".
const levelsText = (levels) =>
  isSingular(levels.length)
    ? t('dashboard.maps.drops.level', { value1: levels[0] })
    : t('dashboard.maps.drops.levels', { value1: levels[0], value2: levels.at(-1) });
</script>

<template>
  <div class="flex-1 min-h-0 grid grid-cols-[minmax(180px,240px)_minmax(0,1fr)] min-[1280px]:grid-cols-[minmax(220px,280px)_minmax(0,1fr)] gap-4">
    <section class="flex flex-col min-h-0 rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02]">
      <header class="flex items-center gap-2 px-4 h-11 border-b border-white/[0.06] shrink-0">
        <h2 class="text-[14px] font-semibold text-slate-100">{{ t('dashboard.maps.title') }}</h2>
        <span v-if="maps" class="px-2 rounded bg-white/[0.06] text-[11px] font-mono text-slate-300">{{ maps.length }}</span>
      </header>
      <div v-if="!maps" class="flex-1 flex items-center justify-center text-[13px] text-slate-300">{{ waitText(t('dashboard.lootPanel.loading')) }}</div>
      <div v-else-if="!maps.length" class="flex-1 flex items-center justify-center px-6 text-center text-[13px] leading-relaxed text-slate-300">
        {{ texts.empty?.title }}
      </div>
      <div v-else class="flex-1 min-h-0 overflow-y-auto py-1" role="listbox" :aria-label="t('dashboard.maps.drops.map')" @keydown="onKey">
        <button
          v-for="entry in maps"
          :key="entry.area"
          :data-area="entry.area"
          role="option"
          :aria-selected="entry.area === selected"
          :tabindex="entry.area === selected ? 0 : -1"
          :class="[
            'w-full flex items-center justify-between gap-3 px-4 py-2 text-left transition-colors outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-gold/60',
            entry.area === selected ? 'bg-gold/[0.08] shadow-[inset_2px_0_0_#e8b75a]' : 'hover:bg-white/[0.03]',
          ]"
          @click="selected = entry.area"
        >
          <span class="min-w-0">
            <span class="block text-[13px] text-slate-100 truncate">{{ entry.area_name }}</span>
            <span class="block text-[11px] text-slate-300 truncate"
              >{{ plural(entry.runs) }}<template v-if="entry.levels?.length"> · {{ levelsText(entry.levels) }}</template></span
            >
          </span>
          <span class="shrink-0 text-right">
            <span class="block font-mono text-[12px] tabular-nums text-slate-200" :title="dropWarning(entry)">{{ dropValue(entry, entry.loot_per_map) }}</span>
            <span class="block text-[11px] text-slate-300">{{ t('dashboard.maps.drops.divMap') }}</span>
          </span>
        </button>
      </div>
      <p
        v-if="maps && texts.note"
        class="shrink-0 px-4 py-2 border-t border-white/[0.06] text-[12px] leading-snug text-slate-300"
        role="note"
        :title="texts.note"
      >
        <span class="line-clamp-3">{{ texts.note }}</span>
      </p>
      <button
        v-if="hasUnreadable"
        type="button"
        class="px-4 py-2 text-left text-xs text-amber-200 underline underline-offset-2 hover:text-amber-100 focus-visible:outline-gold"
        @click="$emit('show-unreadable')"
      >
        {{ unreadableLabel() }}
      </button>
    </section>

    <section class="flex flex-col min-h-0 rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02]">
      <header class="flex items-center justify-between gap-3 px-4 h-11 border-b border-white/[0.06] shrink-0">
        <div class="flex items-baseline gap-2 min-w-0">
          <h2 class="text-[14px] font-semibold text-slate-100 truncate">
            {{ map ? t('dashboard.maps.drops.whatDrops', { area_name: map.area_name }) : t('dashboard.maps.drops.dropsPerMap') }}
          </h2>
          <span v-if="map" class="shrink-0 text-[12px] text-slate-300" :title="dropWarning(map)">{{
            t('dashboard.maps.drops.averageLootDivPerMap', { value1: plural(map.runs), value2: dropValue(map, map.loot_per_map) })
          }}</span>
        </div>
        <span class="shrink-0 text-[11px] text-slate-300">{{ t('dashboard.maps.drops.itemsAppearances', { MIN_APPEARANCES }) }}</span>
      </header>
      <p v-if="shareNote" class="shrink-0 px-4 py-2 border-b border-white/[0.06] text-[12px] text-slate-300" role="note">{{ shareNote }}</p>

      <div v-if="!map" class="flex-1 flex items-center justify-center px-8 text-center text-[13px] leading-relaxed text-slate-300">
        <template v-if="!maps">{{ waitText(t('dashboard.lootPanel.loading')) }}</template>
        <template v-else>{{ texts.empty?.detail }}</template>
      </div>

      <div v-else class="flex-1 min-h-0 overflow-auto">
        <div :class="showShares ? 'min-w-[666px]' : 'min-w-[554px]'" role="table" :aria-label="t('dashboard.maps.drops.drops', { area_name: map.area_name })">
          <div :class="[rowLayout, 'sticky top-0 z-10 h-9 px-4 label bg-card border-b border-white/[0.06]']" role="row">
            <span role="columnheader">{{ t('dashboard.costProfiles.item') }}</span>
            <template v-for="column in columns" :key="column.key">
              <span v-if="column.key === 'avg_quantity'" class="text-right" role="columnheader">{{ column.label }}</span>
              <span
                v-else
                role="columnheader"
                :aria-sort="sort === column.key ? 'descending' : 'none'"
                :class="['flex', column.key === 'frequency' ? 'justify-start' : 'justify-end']"
              >
                <button
                  :class="[
                    'flex h-7 items-center gap-1 -mx-1 px-1 rounded transition-colors outline-none focus-visible:ring-1 focus-visible:ring-gold/60',
                    column.key === 'frequency' ? 'text-left' : 'flex-row-reverse text-right',
                    sort === column.key ? 'text-slate-100' : 'text-slate-300 hover:text-slate-200',
                  ]"
                  :title="t('dashboard.maps.drops.sort', { value1: column.label.toLowerCase() })"
                  @click="sort = column.key"
                >
                  <span>{{ column.label }}</span>
                  <ChevronDownIcon :class="['w-3.5 h-3.5 shrink-0', sort !== column.key && 'opacity-0']" aria-hidden="true" />
                </button>
              </span>
            </template>
          </div>

          <p v-if="!items.length && map.quantity !== 0" class="px-4 py-10 text-center text-[13px] leading-relaxed text-slate-300">
            {{ t('dashboard.maps.drops.itemAppearedTimesSelection', { MIN_APPEARANCES, area_name: map.area_name }) }}
          </p>

          <div v-for="item in items" :key="item.id" :class="[rowLayout, 'h-12 px-4 border-b border-white/[0.04] hover:bg-white/[0.02]']" role="row">
            <span role="cell" class="flex items-center gap-3 min-w-0">
              <img v-if="item.icon" :src="item.icon" alt="" class="w-7 h-7 shrink-0 object-contain" />
              <span v-else class="w-7 h-7 shrink-0 rounded bg-white/[0.05]" aria-hidden="true"></span>
              <span class="min-w-0">
                <span class="block text-[13px] text-slate-100 truncate" :title="itemLabel(item)">{{ itemLabel(item) }}</span>
                <span v-if="item.id === UNIDENTIFIED_UNIQUE" class="block text-[11px] text-amber-200 truncate">{{
                  t('dashboard.maps.drops.unnamedChooseMapsTab')
                }}</span>
                <span v-else-if="item.category" class="block text-[11px] text-slate-300 truncate">{{ categoryLabel(item.category) }}</span>
              </span>
            </span>
            <span role="cell" class="flex items-center gap-3 min-w-0">
              <span class="relative flex-1 h-1.5 rounded-full bg-white/[0.06]" aria-hidden="true">
                <span
                  v-if="Number.isFinite(item.frequency)"
                  class="absolute inset-y-0 left-0 rounded-full bg-[#338ced]"
                  :style="{ width: `${Math.max(2, item.frequency * 100).toFixed(1)}%` }"
                ></span>
              </span>
              <span class="w-[74px] shrink-0 text-right">
                <span class="font-mono text-[12px] tabular-nums text-slate-100">{{ pct(item.frequency) }}</span>
                <span class="ml-1 font-mono text-[11px] tabular-nums text-slate-300">{{ item.appearances }}/{{ map.runs }}</span>
              </span>
            </span>
            <span role="cell" class="text-right font-mono text-[12px] tabular-nums text-slate-300" :title="estimatedNote(item)"
              >{{ estimatedPrefix(item) }}×{{ fixed(item.avg_quantity, item.avg_quantity >= 10 ? 0 : 1) }}</span
            >
            <span role="cell" class="text-right font-mono text-[12px] tabular-nums text-slate-100" :title="dropWarning(item)">{{ dropValue(item) }}</span>
            <span v-if="showShares" role="cell" class="flex items-center justify-end gap-2">
              <template v-if="metric(item, 'share') !== null">
                <span class="relative w-12 h-1.5 rounded-full bg-white/[0.06]" aria-hidden="true">
                  <span
                    class="absolute inset-y-0 right-0 rounded-full bg-emerald-400/70"
                    :style="{ width: `${Math.max(4, (item.share / maxShare) * 100).toFixed(1)}%` }"
                  ></span>
                </span>
                <span class="w-9 text-right font-mono text-[12px] tabular-nums text-slate-200" :title="estimatedNote(map)"
                  >{{ estimatedPrefix(map) }}{{ pct(item.share) }}</span
                >
              </template>
            </span>
          </div>

          <div
            v-if="map.others.value_per_map > 0 || map.others.unpriced > 0 || hasUncertainPrice(map.others)"
            :class="[rowLayout, 'h-10 px-4 border-b border-white/[0.04]']"
            role="row"
          >
            <span role="cell" class="col-span-3 pl-[38px] text-[12px] italic text-slate-300 truncate">{{
              t('dashboard.maps.drops.otherItemsFewerThanAppearances', { MIN_APPEARANCES })
            }}</span>
            <span role="cell" class="text-right font-mono text-[12px] tabular-nums text-slate-300" :title="dropWarning(map.others)">{{
              dropValue(map.others)
            }}</span>
            <span v-if="showShares" role="cell" class="pr-0 text-right font-mono text-[12px] tabular-nums text-slate-300" :title="estimatedNote(map)">{{
              hasQuotedUnits(map.others) ? estimatedPrefix(map) + pct(map.others.share) : ''
            }}</span>
          </div>
          <div v-if="items.length" :class="[rowLayout, 'h-10 px-4']" role="row">
            <span role="cell" class="col-span-3 pl-[38px] text-[12px] font-medium text-slate-200">{{ t('dashboard.maps.drops.lootPerMap') }}</span>
            <span role="cell" class="text-right font-mono text-[12px] font-semibold tabular-nums text-slate-100" :title="dropWarning(map)">{{
              dropValue(map, map.loot_per_map)
            }}</span>
            <span v-if="showShares" role="cell" class="text-right font-mono text-[12px] tabular-nums text-slate-300">100%</span>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>
