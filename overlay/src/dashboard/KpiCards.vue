<script setup>
import { t } from '../i18n/index.js';

// Cards at the top of Maps, in reading order: Profit | Div/h in map | Time and maps | Inventory.
import { computed, ref } from 'vue';
import { PauseIcon } from '@heroicons/vue/16/solid';
import { div, durationWords, signed } from '../format.js';
import { markedRate } from '../rates.js';
import { coverageNote } from '../coverage.js';
import Sparkline from './Sparkline.vue';
import ConfidenceBadge from './ConfidenceBadge.vue';
import InfoPopover from './InfoPopover.vue';
import { legend, legendLabel } from '../confidence.js';
import Uncertain from '../components/Uncertain.vue';
import { pauseTitle } from './stats.js';

const props = defineProps({
  totals: { type: Object, required: true },
  cumulative: { type: Array, default: () => [] },
  inventory: { type: Number, default: null },
  inventoryUnpriced: Boolean,
  pauseHideout: Boolean,
  // Below 1100 px: shorter cards, 24 px number, and 32 px sparkline.
  compact: Boolean,
  // Session time and Div/h including Hideout only exist for the active session with the "All" period.
  inSession: Boolean,
  // Current inventory only makes sense alongside the active session's numbers.
  showInventory: Boolean,
  // Period data is still on its way: numbers stay blank so they do not appear to be zero.
  waiting: Boolean,
  // Profit confidence for the maps shown (null with no maps).
  confidence: { type: Object, default: null },
  // Maps from different leagues combined (league.js mixedNote: { text, short, warn }) or null.
  mixed: { type: Object, default: null },
});
const sessionOnly = () => t('dashboard.kpiCards.shownActiveSessionAllPeriod');
// Loading: show no numbers so they do not pass for real data.
const shown = (waiting, text) => (waiting ? '—' : text);
// Rate over a short time is extrapolation (criteria v2, item 16): "—" < 5 min, "~" up to 10 min. The time and marker come from maps
// included in the calculation (never the session confidence).
const mapRate = computed(() => markedRate(props.totals.perHour, props.totals.rateSeconds, props.totals.rateLevel, props.totals.leftOut));
// Maps excluded from Div/h (partial profit or awaiting the reading): the card says how many maps the rate is based on.
const coverage = computed(() => coverageNote(props.totals.coverage));
const realRate = computed(() => markedRate(props.totals.realPerHour, props.totals.realRateSeconds, props.totals.realRateLevel, props.totals.leftOut));
const inventoryNote = computed(() => {
  if (props.waiting || !props.inventoryUnpriced) return '';
  return props.inventory == null ? t('dashboard.kpiCards.pricedItems') : t('dashboard.kpiCards.subtotalPricedItems');
});

// The legend opens without covering this card if it fits in the window.
const profitCard = ref(null);

const card = (compact) => ['min-w-0 rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02] px-4 flex flex-col', compact ? 'pt-3 pb-2' : 'min-h-28 pt-3 pb-3'];
const big = (compact) => ['num-display leading-none', compact ? 'text-[24px]' : 'text-[28px]'];
// The value never wraps ("5 min 34 s" at 200% zoom). The label is shortened with an ellipsis instead.
const row = 'flex items-baseline justify-between gap-2 whitespace-nowrap [&>:first-child]:min-w-0 [&>:first-child]:truncate';
</script>

<template>
  <div
    :class="[
      'grid gap-4',
      showInventory ? 'grid-cols-[1.2fr_1.2fr_1fr_0.8fr]' : 'grid-cols-[1.2fr_1.2fr_1fr]',
      'shrink-0 transition-opacity motion-reduce:transition-none',
      waiting && 'opacity-40',
    ]"
    :aria-busy="waiting"
  >
    <article ref="profitCard" :class="[card(compact), '@container']">
      <div class="flex flex-wrap items-baseline justify-between gap-x-2 min-w-0">
        <span class="inline-flex items-center gap-1"
          ><span class="label">{{ t('dashboard.kpiCards.profit') }}</span
          ><span class="inline-flex self-center -my-1"><InfoPopover :label="legendLabel()" :items="legend()" :keep="() => profitCard" /></span
        ></span>
        <span v-if="!waiting" class="font-mono text-[11px] text-slate-300 truncate">{{
          t('dashboard.kpiCards.lootCost', { value1: div(totals.gross), value2: div(totals.cost) })
        }}</span>
      </div>
      <div class="mt-2 flex flex-wrap items-baseline gap-x-2 gap-y-1 min-w-0">
        <span :class="[big(compact), waiting ? 'text-slate-400' : totals.loot < 0 ? 'text-rose-300' : 'text-emerald-300']"
          ><Uncertain :confidence="waiting ? null : confidence" mark-size="0.6em">{{ shown(waiting, signed(totals.loot)) }}</Uncertain></span
        >
        <span class="text-[12px] text-slate-300">div</span>
        <!-- Narrow card (< 300 px): the badge moves down to its own line without extending past the card. -->
        <ConfidenceBadge
          v-if="!waiting && confidence"
          class="ml-auto self-center max-w-full @max-[300px]:ml-0 @max-[300px]:basis-full"
          :confidence="confidence"
        />
      </div>
      <!-- Combined leagues: one line here, alongside the profit it qualifies (previously an extra banner at the top). -->
      <p
        v-if="!waiting && mixed"
        role="status"
        :class="['mt-1 text-[11px] leading-tight truncate', mixed.warn ? 'text-amber-200' : 'text-slate-300']"
        :title="mixed.text"
      >
        {{ mixed.short }}
      </p>
      <div v-if="waiting" class="mt-auto" :style="{ height: `${compact ? 32 : 28}px` }"></div>
      <Sparkline
        v-else
        class="mt-auto"
        :points="cumulative"
        color="#34d399"
        :height="compact ? 32 : 28"
        zero
        :format="(v) => `${signed(v)} div`"
        :end-label="(v) => (v === 0 ? '0' : signed(v))"
      />
    </article>

    <article :class="card(compact)">
      <div class="label">{{ t('dashboard.kpiCards.divHMaps') }}</div>
      <div class="mt-2 flex items-baseline gap-2">
        <span :class="[big(compact), 'text-slate-100']" :title="mapRate.title">{{ shown(waiting, mapRate.text) }}</span>
        <span class="text-[12px] text-slate-300">div/h</span>
      </div>
      <div
        class="mt-auto flex items-center gap-1 text-[12px] text-slate-300"
        :title="pauseHideout ? pauseTitle() : t('dashboard.kpiCards.alsoIncludesTimeHideout')"
      >
        {{ t('dashboard.kpiCards.divHHideout') }}
        <span v-if="waiting" class="font-mono text-slate-300">—</span>
        <span v-else-if="!inSession && totals.realPerHour == null" class="text-[11px] text-slate-300" :title="sessionOnly()">{{
          t('dashboard.kpiCards.activeSession')
        }}</span>
        <span v-else class="font-mono text-slate-200" :title="realRate.title">{{ realRate.text }}</span>
        <PauseIcon v-if="pauseHideout" class="w-3 h-3" aria-hidden="true" />
      </div>
    </article>

    <article :class="[card(compact), 'justify-between text-[12px] leading-4']">
      <div :class="row">
        <span class="label" :title="t('dashboard.kpiCards.timeMaps')">{{
          compact ? t('dashboard.kpiCards.maps') : t('dashboard.kpiCards.timeMaps')
        }}</span><span class="font-mono text-slate-200">{{ shown(waiting, durationWords(totals.seconds)) }}</span>
      </div>
      <div :class="row">
        <span class="label flex items-center gap-1" :title="t('dashboard.kpiCards.sessionTime')">
          {{ compact ? t('dashboard.kpiCards.session') : t('dashboard.kpiCards.sessionTime') }}
          <span v-if="pauseHideout" class="text-slate-400" :title="pauseTitle()" role="img" :aria-label="pauseTitle()"><PauseIcon class="w-3 h-3" /></span>
        </span>
        <span v-if="waiting" class="font-mono text-slate-300">—</span>
        <span v-else-if="!inSession && totals.sessionSeconds == null" class="text-[11px] text-slate-300" :title="sessionOnly()">{{
          t('dashboard.kpiCards.activeSession')
        }}</span>
        <span v-else class="font-mono text-slate-200">{{ totals.sessionSeconds == null ? '—' : durationWords(totals.sessionSeconds) }}</span>
      </div>
      <div :class="row">
        <span class="label">{{ t('dashboard.maps.title') }}</span><span class="font-mono text-slate-100"
          >{{ shown(waiting, totals.count)
          }}<span v-if="!waiting && coverage" class="ml-1 text-[11px] text-amber-300" :title="coverage.title">· {{ coverage.short }}</span></span
        >
      </div>
      <div :class="row">
        <span class="label" :title="t('dashboard.kpiCards.averagePerMap')">{{ t('dashboard.kpiCards.averageMap') }}</span><span
          class="font-mono text-slate-200"
          >{{ shown(waiting, durationWords(totals.average)) }}</span
        >
      </div>
      <div :class="row">
        <span class="label">{{ t('dashboard.kpiCards.deaths') }}</span><span :class="['font-mono', totals.deaths ? 'text-rose-300' : 'text-slate-300']">{{
          shown(waiting, totals.deaths)
        }}</span>
      </div>
    </article>

    <article v-if="showInventory" :class="card(compact)">
      <div class="label">{{ t('dashboard.kpiCards.inventory') }}</div>
      <div class="mt-2 flex items-baseline gap-2">
        <span :class="[big(compact), 'text-slate-100']" :title="inventoryNote || undefined">
          {{ inventory == null || waiting ? '—' : div(inventory) }}<template v-if="inventoryNote"> ?</template>
        </span>
        <span v-if="!inventoryNote || inventory != null" class="text-[12px] text-slate-300">div</span>
      </div>
      <div class="mt-auto text-[11px] leading-snug text-slate-300">{{ t('dashboard.kpiCards.lastGridCapturedHideout') }}</div>
    </article>
  </div>
</template>
