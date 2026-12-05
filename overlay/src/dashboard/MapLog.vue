<script setup>
import { t } from '../i18n/index.js';

import { computed, inject, ref, watch } from 'vue';
import { ChevronLeftIcon, ChevronRightIcon } from '@heroicons/vue/24/outline';
import { ExclamationTriangleIcon, GlobeAltIcon, InformationCircleIcon, SparklesIcon } from '@heroicons/vue/16/solid';
import { div, duration, entriesText, signed, staleText, number, clock, date } from '../format.js';
import { runLeagueMark } from '../league.js';
import { unpricedText } from '../quotes.js';
import { mapRateText } from '../rates.js';
import { costOnly } from '../coverage.js';
import { jackpotTitle, isJackpot } from './stats.js';
import CostBadge from './CostBadge.vue';
import InfoPopover from './InfoPopover.vue';
import { legend, legendLabel } from '../confidence.js';
import Uncertain from '../components/Uncertain.vue';
import { ENGINE_WAIT } from '../engineTexts.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
const props = defineProps({
  runs: { type: Array, default: () => [] },
  incompleteRuns: { type: Array, default: () => [] },
  selected: { type: String, default: null },
  live: Boolean,
  // Timestamps (ms) of jackpot maps in the period, from stats.periods[range].by_map[].jackpot_runs.
  jackpots: { type: Set, default: () => new Set() },
  // Below 1100 px: Entries and Deaths become markers next to the name.
  compact: Boolean,
  // Period shown: the empty state explains why and offers the longer period.
  range: { type: String, default: 'session' },
  // state.league (W7): maps from another league, with no recorded league, or without confirmation get a marker.
  league: { type: Object, default: null },
  loading: Boolean,
  // Maps in the period in the database (history only loads the latest ones, but totals and statistics count all of them).
  total: { type: Number, default: 0 },
});
defineEmits(['select', 'range']);
const emptyText = () => ({
  session: {
    get text() {
      return t('dashboard.maps.mapsSessionYet');
    },
    get action() {
      return t('dashboard.maps.viewTodaySMaps');
    },
    next: 'today',
  },
  today: {
    get text() {
      return t('dashboard.maps.mapsToday');
    },
    get action() {
      return t('dashboard.maps.viewAllMaps');
    },
    next: 'all',
  },
  week: {
    get text() {
      return t('dashboard.maps.mapsLastDays');
    },
    get action() {
      return t('dashboard.maps.viewAllMaps');
    },
    next: 'all',
  },
  month: {
    get text() {
      return t('dashboard.maps.mapsLastDays2');
    },
    get action() {
      return t('dashboard.maps.viewAllMaps');
    },
    next: 'all',
  },
  all: {
    get text() {
      return t('dashboard.maps.mapsRecordedYetTheyAppearHere');
    },
  },
});
const empty = computed(() => {
  const choices = emptyText();
  return choices[props.range] || choices.all;
});

const PAGE = 12;
const rowTags = { incomplete: 'div', selectable: 'button' };
const keyOf = (run) => `${run.started_at}|${run.seed}`;
const start = ({ run }) => {
  const time = Date.parse(run.started_at);
  return Number.isFinite(time) ? time : -Infinity;
};
// History is capped (most recent maps). The chip and notice show the actual count for the period.
const list = computed(() => {
  const readable = props.runs.map((run) => ({ run, key: keyOf(run), incomplete: false }));
  if (!props.incompleteRuns.length) return readable;
  const incomplete = props.incompleteRuns.map((run) => ({ run, key: `incomplete:${run.key}`, incomplete: true }));
  return [...readable, ...incomplete].sort((a, b) => start(b) - start(a));
});
const shownCount = computed(() => list.value.length);
const truncated = computed(() => props.total > shownCount.value);
const page = ref(0);
const pages = computed(() => Math.max(1, Math.ceil(shownCount.value / PAGE)));
const visible = computed(() =>
  list.value.slice(page.value * PAGE, (page.value + 1) * PAGE).map((row) => ({
    ...row,
    tag: row.incomplete ? rowTags.incomplete : rowTags.selectable,
    mark: row.incomplete ? null : runLeagueMark(row.run, props.league),
  })),
);
watch(shownCount, () => (page.value = Math.min(page.value, pages.value - 1)));

// Active map with no loot read yet: the balance is only the entry cost, not a loss.
// The state comes from the engine (`run.state`): once a return is read with no drops, the map is confirmed zero.
const pending = costOnly;
// Div/h with little map time is extrapolation: "—" below 5 min and "~" up to 10 min (criteria v2, item 16).
// The "?" map and the one awaiting the return have no Div/h (same rule as the cards), and say why they are excluded.
const rate = (run) => mapRateText(run);

const cols = computed(() =>
  props.compact
    ? 'grid-cols-[minmax(0,3.25fr)_repeat(2,minmax(64px,1fr))_minmax(86px,1.15fr)_repeat(2,minmax(56px,1fr))]'
    : 'grid-cols-[minmax(0,3.25fr)_minmax(56px,0.75fr)_minmax(44px,0.75fr)_repeat(2,minmax(64px,1fr))_minmax(86px,1.15fr)_repeat(2,minmax(56px,1fr))]',
);
const day = (iso) => (iso ? date(iso, { day: '2-digit', month: '2-digit' }) : '');
</script>

<template>
  <section class="flex flex-col min-h-0 rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02]">
    <header class="flex items-center justify-between px-4 h-11 border-b border-white/[0.06]">
      <div class="flex items-center gap-2">
        <h2 class="text-[14px] font-semibold text-slate-100">{{ t('dashboard.maps.title') }}</h2>
        <span v-if="!loading" class="px-2 rounded bg-white/[0.06] text-[11px] font-mono text-slate-300">{{
          truncated ? t('dashboard.maps.shownCount', { shown: number(shownCount), total: number(total) }) : shownCount
        }}</span>
        <span class="inline-flex self-center -my-1"><InfoPopover :label="legendLabel()" :items="legend()" /></span>
      </div>
      <span v-if="live" class="flex items-center gap-1 text-[11px] text-slate-300">
        <span class="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse"></span>{{ t('dashboard.maps.live') }}
      </span>
    </header>
    <!-- Minimum width with its own horizontal scroll: headings do not overlap in a narrow window. -->
    <div class="flex-1 min-h-0 overflow-x-auto flex flex-col">
      <div :class="[compact ? 'min-w-[520px]' : 'min-w-[600px]', 'flex-1 min-h-0 flex flex-col']">
        <div :class="['grid gap-1.5 items-end px-3 py-2 label border-b border-white/[0.06]', cols]">
          <span>{{ t('dashboard.maps.mapTime') }}</span>
          <template v-if="!compact"
            ><span class="text-right">{{ t('dashboard.maps.entries') }}</span
            ><span class="text-right">{{ t('dashboard.kpiCards.deaths') }}</span></template
          >
          <span class="text-right">{{ t('dashboard.lootPanel.loot') }}</span><span class="text-right" data-guide="cost-header">{{
            t('dashboard.maps.cost')
          }}</span
          ><span class="text-right">{{ t('dashboard.kpiCards.profit') }}</span>
          <span class="text-right whitespace-normal leading-tight">{{ t('dashboard.kpiCards.divHMaps') }}</span><span class="text-right">{{
            t('dashboard.maps.duration')
          }}</span>
        </div>
        <div class="flex-1 overflow-y-auto min-h-0">
          <component
            :is="tag"
            v-for="{ run, mark, key, incomplete, tag } in visible"
            :key="key"
            :data-incomplete-map="incomplete ? '' : undefined"
            :class="[
              'w-full grid gap-1.5 items-center px-3 py-2 text-left border-b border-white/[0.04] transition-colors',
              cols,
              !incomplete && (selected === key ? 'bg-gold/[0.08] shadow-[inset_2px_0_0_#e8b75a]' : 'hover:bg-white/[0.03]'),
            ]"
            @click="!incomplete && $emit('select', selected === key ? null : key)"
          >
            <span class="min-w-0">
              <span class="flex items-center gap-1 text-[13px] text-slate-100 min-w-0">
                <span class="truncate">{{ run.name || t('dashboard.maps.unreadable.unreadableArea') }}</span>
                <span v-if="isJackpot(jackpots, run)" class="inline-flex shrink-0 text-gold" :title="jackpotTitle()" role="img" :aria-label="jackpotTitle()">
                  <SparklesIcon class="w-3.5 h-3.5" />
                </span>
                <template v-if="compact">
                  <span v-if="run.entries > 1" class="shrink-0 font-mono text-[11px] text-slate-300" :title="entriesText(run.entries)">×{{ run.entries }}</span>
                  <span v-if="run.stale_entries?.length" class="shrink-0 font-mono text-[11px] text-amber-300" :title="staleText(run)">!</span>
                  <span
                    v-if="run.deaths"
                    class="shrink-0 font-mono text-[11px] text-rose-300"
                    :title="t('dashboard.maps.deathCountTooltip', { count: run.deaths })"
                    >☠{{ run.deaths }}</span
                  >
                </template>
                <span v-if="run.active" class="shrink-0 ml-1 text-[11px] text-emerald-300">{{ t('dashboard.maps.now') }}</span>
              </span>
              <span v-if="incomplete" class="block text-[11px] text-amber-200">{{ t('dashboard.maps.incompleteRecord') }}</span>
              <span class="flex items-center gap-1 whitespace-nowrap font-mono text-[11px] text-slate-300">
                <span v-if="run.started_at" class="min-w-0 truncate">
                  {{ day(run.started_at) }} {{ clock(run.started_at) }}
                  <template v-if="run.area_level != null"> · {{ t('dashboard.maps.level', { area_level: run.area_level }) }}</template>
                </span>
                <span v-if="mark" :class="['inline-flex shrink-0', mark.warn && 'text-amber-200']" :title="mark.title" role="img" :aria-label="mark.text">
                  <component :is="mark.warn ? ExclamationTriangleIcon : GlobeAltIcon" class="w-3.5 h-3.5" aria-hidden="true" />
                </span>
              </span>
            </span>
            <template v-if="!compact">
              <span class="text-right font-mono text-[12px] text-slate-300" :title="run.entries > 1 ? entriesText(run.entries) : ''">
                {{ run.entries > 1 ? `×${run.entries}` : incomplete ? run.entries : '1'
                }}<span v-if="run.stale_entries?.length" class="ml-1 text-amber-300" :title="staleText(run)">!</span>
              </span>
              <span :class="['text-right font-mono text-[12px]', run.deaths ? 'text-rose-300' : 'text-slate-300']">{{
                incomplete ? run.deaths : run.deaths || '—'
              }}</span>
            </template>
            <span v-if="incomplete" class="col-span-4"></span>
            <template v-else>
              <span class="text-right font-mono text-[12px] text-slate-300">
                {{ div(run.loot_divine)
                }}<span
                  v-if="run.unpriced_items"
                  class="ml-1 text-amber-200"
                  :title="unpricedText(run.unpriced_items)"
                  role="img"
                  :aria-label="unpricedText(run.unpriced_items)"
                  >+?</span
                >
              </span>
              <span :class="['flex items-center justify-end gap-1 font-mono text-[12px]', run.cost_divine ? 'text-rose-300' : 'text-slate-300']">
                <CostBadge :check="run.cost_check" data-guide="cost" />{{ run.cost_divine ? div(run.cost_divine) : '—' }}
              </span>
              <span
                v-if="pending(run)"
                class="text-right text-[12px] text-slate-300 whitespace-nowrap"
                :title="t('dashboard.maps.lootCapturedReturnHideout')"
                >{{ t('dashboard.maps.progress') }}</span
              >
              <span v-else :class="['text-right font-mono text-[13px] font-semibold', run.profit_divine < 0 ? 'text-rose-300' : 'text-emerald-300']"
                ><Uncertain :confidence="run.confidence">{{ signed(run.profit_divine) }}</Uncertain></span
              >
              <span :class="['text-right font-mono text-[12px]', rate(run).state === 'firm' ? 'text-slate-200' : 'text-slate-300']" :title="rate(run).title">{{
                rate(run).text
              }}</span>
            </template>
            <span class="text-right font-mono text-[12px] text-slate-300">{{ run.seconds == null ? '' : duration(run.seconds) }}</span>
          </component>
          <div v-if="!shownCount" class="py-16 px-6 flex flex-col items-center gap-2 text-center text-[13px] text-slate-300">
            <template v-if="loading">{{ waitText(t('dashboard.lootPanel.loading')) }}</template>
            <template v-else>
              <span>{{ empty.text }}</span>
              <button
                v-if="empty.next"
                class="h-7 px-3 rounded-md text-[12px] bg-white/[0.06] text-slate-200 hover:bg-white/10 transition-colors"
                @click="$emit('range', empty.next)"
              >
                {{ empty.action }}
              </button>
            </template>
          </div>
        </div>
      </div>
    </div>
    <p v-if="truncated && !loading" class="flex items-start gap-2 px-4 py-2 border-t border-white/[0.06] text-[12px] leading-snug text-slate-300" role="note">
      <InformationCircleIcon class="mt-px w-4 h-4 shrink-0 text-slate-400" aria-hidden="true" />
      <span>{{ t('dashboard.maps.showingMostRecentMapsProfitDiv', { value1: number(shownCount), value2: number(total) }) }}</span>
    </p>
    <footer v-if="pages > 1" class="flex items-center justify-center gap-1 py-2 border-t border-white/[0.06]">
      <button
        class="w-7 h-7 rounded-md flex items-center justify-center text-slate-400 hover:bg-white/10 disabled:opacity-30"
        :disabled="page === 0"
        :aria-label="t('dashboard.maps.previousPage')"
        @click="page--"
      >
        <ChevronLeftIcon class="w-4 h-4" />
      </button>
      <span class="px-2 font-mono text-[12px] text-slate-300">{{ page + 1 }} / {{ pages }}</span>
      <button
        class="w-7 h-7 rounded-md flex items-center justify-center text-slate-400 hover:bg-white/10 disabled:opacity-30"
        :disabled="page >= pages - 1"
        :aria-label="t('dashboard.maps.nextPage')"
        @click="page++"
      >
        <ChevronRightIcon class="w-4 h-4" />
      </button>
    </footer>
  </section>
</template>
