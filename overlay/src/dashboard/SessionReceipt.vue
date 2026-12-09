<script setup>
import { sessionName } from './sessions.js';
import { itemLabel } from '../itemLabels.js';
import { engineMessageText } from '../engineTexts.js';
import { t } from '../i18n/index.js';

// Session receipt: appears when starting a new session (for the one that closed) or via the
// "Receipt" button in Settings › Sessions. Exports the session's maps as CSV.
import { computed, ref, useId } from 'vue';
import { ArrowDownTrayIcon, ExclamationTriangleIcon, XMarkIcon } from '@heroicons/vue/24/outline';
import { div, durationWords, signed, writable, date } from '../format.js';
import { mixKind, receiptLeagues } from '../league.js';
import { hasUncertainPrice, partMark, priceWarningText, unpricedText } from '../quotes.js';
import { markedRate } from '../rates.js';
import { coverageNote } from '../coverage.js';
import Uncertain from '../components/Uncertain.vue';
import ConfidenceBadge from './ConfidenceBadge.vue';
import InfoPopover from './InfoPopover.vue';
import { legend, legendLabel, LEVEL_TEXT, prefixOf, suffixOf } from '../confidence.js';
import { useDialog, useBackdrop } from './dialog.js';

const props = defineProps({
  receipt: { type: Object, required: true },
  // Export result ({ ok, message }) to show in the footer.
  exported: { type: Object, default: null },
  exporting: Boolean,
});
const emit = defineEmits(['close', 'export']);
const backdrop = useBackdrop(() => emit('close'));

const panel = ref(null);
const titleId = useId();
// The legend opens without covering this row if it fits in the window.
const profitLine = ref(null);
useDialog(panel, { close: () => emit('close') });

const r = computed(() => props.receipt);
const topDropUnpriced = computed(() => {
  const drop = r.value.top_drop;
  // Older receipts only carried the total.
  return drop && (drop.unit === null || (drop.unit === undefined && drop.total === 0));
});
const topDropPartial = computed(() => {
  const drop = r.value.top_drop;
  if (drop?.stack_unverified) return '?';
  return drop ? partMark(drop) : '';
});
// Short session: the rate is extrapolated (criteria v2, item 16). The "~" is based on the maps included in the calculation (`rate_level`).
const mapRate = computed(() => markedRate(r.value.rate_map, r.value.rate_map_seconds, r.value.rate_level, r.value.coverage?.left_out));
const realRate = computed(() => markedRate(r.value.rate_real, r.value.rate_real_seconds, r.value.rate_level, r.value.coverage?.left_out));
// Median of previous sessions: the engine says if any is estimated or short. The sentence disappears when this session's rate is hidden.
const medianRate = computed(() => markedRate(r.value.compare.rate_p50, Infinity, r.value.compare.rate_level));
const medianProfit = computed(() => {
  const { profit_p50: value, profit_level: level } = r.value.compare;
  if (!writable(value)) return null;
  const mark = suffixOf({ level });
  return {
    text: `${prefixOf({ level })}${signed(value)}${mark ? ` ${mark}` : ''}`,
    title: level === 'approx' || level === 'unknown' ? LEVEL_TEXT[level] : undefined,
  };
});
// Which sessions the rate sentence refers to: those without Div/h (too little time, only "?" maps) are excluded, and
// the engine only sends the sentence with 3 or more.
const rateGroup = computed(() => {
  const { sessions: all, rate_sessions: rated = all } = r.value.compare;
  return rated === all ? t('dashboard.sessionReceipt.them') : t('dashboard.sessionReceipt.divH', { rated });
});
// Rates only use maps included in the Div/h calculation (coverage.js). The receipt states how many when some are excluded.
const coverage = computed(() => coverageNote(r.value.coverage));
const dateTime = (iso) => (iso ? date(iso, { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : t('common.now'));
const period = computed(() => `${dateTime(r.value.session.started_at)} – ${dateTime(r.value.session.ended_at)}`);
const sessions = (n) => `${n} ${n === 1 ? t('dashboard.sessionReceipt.previousSession') : t('dashboard.sessionReceipt.previousSessions')}`;
// League(s) of the session's maps (W7). Comparisons only use sessions from the same league: each league is its own economy.
const leagues = computed(() => receiptLeagues(r.value.leagues));
const sameLeague = computed(() => (leagues.value && r.value.leagues.length === 1 ? t('dashboard.sessionReceipt.sameLeague') : ''));
const unpriced = computed(() => unpricedText(r.value.unpriced_items || 0));
const compareText = computed(() => {
  const c = r.value.compare;
  if (c.mixed) {
    return mixKind(r.value.leagues.map((row) => row.league)) === 'legacy'
      ? t('dashboard.sessionReceipt.someMapsSessionRecordedLeagueOlder')
      : t('dashboard.sessionReceipt.sessionMapsMoreThanOneLeague');
  }
  if (!c.enough)
    return c.sessions
      ? t('dashboard.sessionReceipt.sTooEarlyCompareLeastNeeded', { value1: sessions(c.sessions), sameLeague: sameLeague.value })
      : t('dashboard.sessionReceipt.firstSessionMapsComparisonStartsNext', { value1: sameLeague.value ? t('dashboard.sessionReceipt.inThisLeague') : '' });
  return t('dashboard.sessionReceipt.compared', { value1: sessions(c.sessions), sameLeague: sameLeague.value });
});
const profitClass = computed(() => (r.value.profit_divine < 0 ? 'text-rose-300' : 'text-emerald-300'));
const line = 'flex items-baseline gap-2 text-[12px]';
const leader = 'flex-1 border-b border-dotted border-white/15 translate-y-[-3px]';
</script>

<template>
  <div
    class="modal absolute inset-0 z-[65] flex items-center justify-center p-6 bg-black/55"
    @mousedown="backdrop.mousedown"
    @mouseup="backdrop.mouseup"
    @click="backdrop.click"
  >
    <div
      ref="panel"
      role="dialog"
      aria-modal="true"
      :aria-labelledby="titleId"
      class="modal-panel w-[440px] max-w-full max-h-[min(680px,100%)] flex flex-col rounded-xl bg-ink ring-1 ring-white/10 shadow-2xl overflow-hidden"
    >
      <header class="flex items-start justify-between gap-3 pl-5 pr-2 pt-3 pb-3 border-b border-dashed border-white/15 shrink-0">
        <div class="min-w-0">
          <p class="label">{{ receipt.closed ? t('dashboard.sessionReceipt.sessionEnded') : t('dashboard.sessionReceipt.sessionReceipt') }}</p>
          <h2 :id="titleId" class="mt-1 text-[16px] font-semibold text-slate-100 truncate">{{ sessionName(receipt.session) }}</h2>
          <p class="font-mono text-[11px] text-slate-300">{{ period }}</p>
        </div>
        <button
          class="w-8 h-8 rounded-md flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10"
          :title="t('dashboard.drawer.closeEsc')"
          :aria-label="t('dashboard.dashboardCloseDialog.close')"
          @click="emit('close')"
        >
          <XMarkIcon class="w-4 h-4" />
        </button>
      </header>

      <div class="flex-1 min-h-0 overflow-y-auto px-5 py-4 flex flex-col gap-4">
        <div class="flex items-end justify-between gap-3">
          <div>
            <p class="flex items-center gap-1">
              <span class="label">{{ t('dashboard.kpiCards.profit') }}</span><span class="inline-flex self-center -my-1"
                ><InfoPopover :label="legendLabel()" :items="legend()" :keep="() => profitLine"
              /></span>
            </p>
            <p ref="profitLine" class="mt-1 flex items-baseline gap-2">
              <span :class="['num-display text-[28px] leading-none', profitClass]"
                ><Uncertain :confidence="receipt.confidence" mark-size="0.6em">{{ signed(receipt.profit_divine) }}</Uncertain></span
              >
              <span class="text-[12px] text-slate-300">div</span>
            </p>
            <p class="mt-1 font-mono text-[11px] text-slate-300">
              {{ t('dashboard.sessionReceipt.lootCost', { value1: div(receipt.loot_divine), value2: div(receipt.cost_divine) }) }}
            </p>
            <p v-if="unpriced" class="mt-1 text-[11px] text-amber-200" role="status">{{ unpriced }}</p>
          </div>
          <ConfidenceBadge v-if="receipt.confidence" :confidence="receipt.confidence" :scope="{ session: receipt.session.id, range: 'all' }" />
        </div>

        <div class="flex flex-col gap-2">
          <div v-if="leagues" :class="line">
            <span class="text-slate-300 shrink-0">{{ receipt.leagues.length > 1 ? t('dashboard.sessionReceipt.leagues') : t('common.league') }}</span><span
              :class="leader"
            ></span
            ><span :class="['text-right', receipt.leagues.length > 1 ? 'text-amber-200' : 'text-slate-100']">{{ leagues }}</span>
          </div>
          <div :class="line">
            <span class="text-slate-300">{{ t('dashboard.maps.title') }}</span><span :class="leader"></span
            ><span class="font-mono text-slate-100"
              >{{ receipt.maps }}<span v-if="coverage" class="ml-1 text-[11px] text-amber-300" :title="coverage.title">· {{ coverage.short }}</span></span
            >
          </div>
          <div :class="line">
            <span class="text-slate-300">{{ t('dashboard.kpiCards.timeMaps') }}</span><span :class="leader"></span
            ><span class="font-mono text-slate-100">{{ durationWords(receipt.map_seconds) }}</span>
          </div>
          <div :class="line">
            <span class="text-slate-300">{{ t('dashboard.kpiCards.sessionTime') }}</span><span :class="leader"></span
            ><span class="font-mono text-slate-100">{{ durationWords(receipt.session_seconds) }}</span>
          </div>
          <div :class="line">
            <span class="text-slate-300">{{ t('dashboard.kpiCards.divHMaps') }}</span><span :class="leader"></span
            ><span class="font-mono text-slate-100" :title="mapRate.title">{{ mapRate.text }}</span>
          </div>
          <div :class="line">
            <span class="text-slate-300">{{ t('dashboard.kpiCards.divHHideout') }}</span><span :class="leader"></span
            ><span class="font-mono text-slate-100" :title="realRate.title">{{ realRate.text }}</span>
          </div>
          <div :class="line">
            <span class="text-slate-300">{{ t('dashboard.kpiCards.deaths') }}</span><span :class="leader"></span
            ><span :class="['font-mono', receipt.deaths ? 'text-rose-300' : 'text-slate-300']">{{ receipt.deaths }}</span>
          </div>
        </div>

        <div class="flex flex-col gap-2 pt-3 border-t border-dashed border-white/15">
          <div v-if="receipt.best_map" class="flex items-center justify-between gap-3 text-[12px]">
            <span class="text-slate-300">{{ t('dashboard.sessionReceipt.bestMap') }}</span>
            <span class="flex items-baseline gap-2 min-w-0">
              <span class="text-slate-200 truncate"
                >{{ receipt.best_map.name }} <span class="text-slate-300">· {{ dateTime(receipt.best_map.started_at) }}</span></span
              >
              <span class="font-mono text-emerald-300"
                ><Uncertain :confidence="receipt.best_map.confidence">{{ signed(receipt.best_map.profit_divine) }}</Uncertain></span
              >
            </span>
          </div>
          <div v-if="receipt.top_drop" class="flex items-center justify-between gap-3 text-[12px]">
            <span class="text-slate-300">{{ t('dashboard.sessionReceipt.biggestDrop') }}</span>
            <span class="flex flex-wrap items-center justify-end gap-2 min-w-0">
              <img v-if="receipt.top_drop.icon" :src="receipt.top_drop.icon" alt="" class="w-5 h-5 object-contain shrink-0" />
              <span class="text-slate-200 truncate"
                >{{ itemLabel(receipt.top_drop)
                }}<span v-if="receipt.top_drop.quantity > 1" class="text-slate-300"> ×{{ receipt.top_drop.quantity }}</span></span
              >
              <span v-if="topDropUnpriced" class="text-amber-200">{{ t('prices.quotes.price') }}</span>
              <span v-else class="font-mono text-gold">{{ div(receipt.top_drop.total) }}</span>
              <span
                v-if="topDropPartial"
                class="text-amber-200"
                :title="receipt.top_drop.stack_unverified ? t('common.confidence.stackUnverified') : undefined"
                >{{ topDropPartial }}</span
              >
              <span
                v-if="hasUncertainPrice(receipt.top_drop)"
                class="inline-flex min-w-0 items-center gap-1 wrap-anywhere text-amber-200"
                :title="priceWarningText(receipt.top_drop)"
              >
                <ExclamationTriangleIcon class="w-3 h-3 shrink-0" aria-hidden="true" />
                {{ t('dashboard.maps.review.uncertainPrice') }}
              </span>
            </span>
          </div>
        </div>

        <div class="flex flex-col gap-2 pt-3 border-t border-dashed border-white/15 text-[12px]">
          <p class="text-slate-300">{{ compareText }}</p>
          <template v-if="receipt.compare.enough">
            <p class="text-slate-300">
              {{ t('dashboard.sessionReceipt.profitAbove') }} <strong class="text-slate-100">{{ receipt.compare.profit_better_than }}%</strong>
              {{ t('dashboard.sessionReceipt.them') }}
              <span v-if="medianProfit" class="font-mono" :title="medianProfit.title">{{
                t('dashboard.sessionReceipt.medianDiv', { text: medianProfit.text })
              }}</span>
            </p>
            <p v-if="receipt.compare.rate_better_than != null && mapRate.state !== 'none'" class="text-slate-300">
              {{ t('dashboard.sessionReceipt.divHMapsAbove') }} <strong class="text-slate-100">{{ receipt.compare.rate_better_than }}%</strong> {{ rateGroup }}
              <span class="font-mono">{{ t('dashboard.sessionReceipt.median', { text: medianRate.text }) }}</span>
            </p>
          </template>
        </div>
      </div>

      <footer class="flex items-center justify-between gap-3 px-5 py-3 border-t border-white/[0.06] shrink-0">
        <span :class="['text-[11px]', exported?.ok === false ? 'text-rose-300' : 'truncate text-slate-300']" role="status">{{
          engineMessageText(exported)
        }}</span>
        <span class="flex gap-2 shrink-0">
          <button
            class="h-8 pl-3 pr-3 rounded-md flex items-center gap-2 text-[13px] text-slate-200 bg-white/[0.06] ring-1 ring-white/10 enabled:hover:bg-white/10 disabled:opacity-50 disabled:cursor-wait"
            :disabled="exporting"
            @click="emit('export', receipt.session.id)"
          >
            <ArrowDownTrayIcon class="w-4 h-4" />{{ exporting ? t('dashboard.sessionReceipt.exporting') : t('dashboard.sessionReceipt.exportCsv') }}
          </button>
          <button data-autofocus class="h-8 px-3 rounded-md text-[13px] font-medium bg-gold/90 text-ink hover:bg-gold" @click="emit('close')">
            {{ t('dashboard.dashboardCloseDialog.close') }}
          </button>
        </span>
      </footer>
    </div>
  </div>
</template>
