<script setup>
import { t } from '../i18n/index.js';

import { computed, onMounted, ref, watch } from 'vue';
import { CheckCircleIcon, ExclamationTriangleIcon, QuestionMarkCircleIcon } from '@heroicons/vue/16/solid';
import { LEVEL_TEXT, reasonText, shownFirmPercent } from '../confidence.js';
import { checkLevel, checkNote, checkTitle } from './runCheck.js';
import BasePicker from './BasePicker.vue';
import UnknownCells from './UnknownCells.vue';
import ReadingReport from '../components/ReadingReport.vue';
import RunWarningItems from './RunWarningItems.vue';

// "Review profit" for the selected map: why the number is estimated or incomplete, the
// unread items (with their crops), and the loot baseline. Hidden when there is nothing to review.
const props = defineProps({
  run: { type: Object, required: true },
  // Engine response to `run_check` (cells and entries). Null until it arrives.
  check: { type: Object, default: null },
  catalog: { type: Array, default: () => [] },
});
const emit = defineEmits(['command', 'need-catalog']);

const TIP_KEY = 'truediv.labelUploadTipSeen';
const key = computed(() => ({ started_at: props.run.started_at, seed: props.run.seed }));
const mine = computed(() => props.check && props.check.started_at === props.run.started_at && props.check.seed === props.run.seed);
const cells = computed(() => (mine.value ? (props.check.cells ?? []) : []));
// The baseline only appears when missing, stale, or picked manually.
const entries = computed(() => (mine.value ? (props.check.entries ?? []).filter((e) => e.manual || e.kind !== 'fresh') : []));
const confidence = computed(() => props.run.confidence);
const level = computed(() => checkLevel(props.run));
const title = computed(() => checkTitle(props.run));
const note = computed(() => checkNote(props.run));
const visible = computed(() => level.value !== 'firm' || confidence.value?.manual_base || cells.value.length > 0);
const reasons = computed(() =>
  (confidence.value?.reasons ?? []).map((reason) => ({
    ...reason,
    items: reason.items ?? (mine.value ? props.check.warning_items?.[reason.code] : undefined),
  })),
);
const share = computed(() => shownFirmPercent(confidence.value));
const oldMap = computed(() => mine.value && !props.check.entries?.length && reasons.value.some((r) => r.code === 'no_base' || r.code === 'stale_base'));
const tipSeen = ref(localStorage.getItem(TIP_KEY) === '1');
const showTip = computed(
  () =>
    mine.value &&
    !props.check.label_upload &&
    !tipSeen.value &&
    cells.value.some((c) => c.status === 'labeled' && !c.consumption_side && !c.confidence_only && !c.stack_side),
);
function closeTip() {
  tipSeen.value = true;
  localStorage.setItem(TIP_KEY, '1');
}

// Request again when the map changes or its profit changes (label, baseline, removal).
const signature = computed(
  () => `${props.run.started_at}|${props.run.seed}|${props.run.loot_divine}|${props.run.unknown_pending}|${level.value}|${confidence.value?.manual_base}`,
);
const request = () => emit('command', 'run_check', key.value);
onMounted(request);
watch(signature, request);

const send = (cmd, extra) => emit('command', cmd, extra);
const ICONS = { firm: CheckCircleIcon, approx: ExclamationTriangleIcon, unknown: QuestionMarkCircleIcon };
const TONE = { firm: 'text-emerald-300', approx: 'text-amber-200', unknown: 'text-amber-300' };
</script>

<template>
  <section v-if="visible || run.reading_records?.length" class="rounded-xl ring-1 ring-white/[0.07] bg-white/[0.02]" aria-labelledby="run-check-title">
    <header class="flex items-center justify-between gap-2 pl-4 pr-4 h-10 border-b border-white/[0.06]">
      <h2 id="run-check-title" class="text-[13px] font-semibold text-slate-100 whitespace-nowrap">{{ t('dashboard.maps.review.reviewProfit') }}</h2>
      <span :class="['flex items-center gap-1 min-w-0 text-[11px] font-medium', TONE[level]]">
        <component :is="ICONS[level]" class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
        <span class="truncate">{{ title }}</span>
        <span v-if="share != null" class="text-slate-300 font-normal whitespace-nowrap">{{ t('dashboard.maps.review.confirmed', { share }) }}</span>
      </span>
    </header>
    <div class="px-4 py-3 flex flex-col gap-3">
      <ul v-if="reasons.length" class="flex flex-col gap-1" :aria-label="LEVEL_TEXT[level]">
        <li v-for="reason in reasons" :key="reason.code" class="flex items-start gap-2 text-[12px] leading-snug text-slate-300">
          <span class="mt-[7px] w-1 h-1 rounded-full bg-amber-300/80 shrink-0" aria-hidden="true"></span>
          <div class="min-w-0 flex-1">
            {{ reasonText(reason) }}
            <RunWarningItems v-if="reason.items?.length" :key="`${run.started_at}|${run.seed}|${reason.code}`" :items="reason.items" />
          </div>
        </li>
      </ul>
      <p v-else-if="note" class="text-[12px] text-slate-300">{{ note }}</p>

      <UnknownCells
        v-if="cells.length"
        :cells="cells"
        :catalog="catalog"
        :max-quantity="check.max_label_quantity"
        @need-catalog="emit('need-catalog')"
        @command="send"
        @refresh="request"
      />

      <BasePicker
        v-if="entries.length"
        :entries="entries"
        :total="run.entries"
        @choose="send('run_base_set', { ...key, ...$event })"
        @reset="send('run_base_reset', { ...key, entry: $event })"
      />
      <p v-if="oldMap" class="text-[11px] text-slate-300">{{ t('dashboard.maps.review.mapBeforeReviewFeatureBaselineCannot') }}</p>

      <div
        v-if="showTip"
        class="flex items-start gap-2 rounded-lg bg-sky-400/[0.06] ring-1 ring-sky-400/20 px-3 py-2 text-[11px] leading-snug text-sky-100"
        role="note"
      >
        <span class="flex-1">{{ t('dashboard.maps.review.wantHelpReaderRecognizeItemSending') }}</span>
        <button class="shrink-0 h-6 px-2 rounded text-sky-200 hover:bg-sky-400/10" @click="closeTip">{{ t('dashboard.maps.review.got') }}</button>
      </div>
      <ReadingReport v-if="run.reading_records?.length" :key="`${run.started_at}|${run.seed}`" :records="run.reading_records" class="text-xs" show-time />
    </div>
  </section>
</template>
