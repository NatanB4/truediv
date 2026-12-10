<script setup>
import { clock } from '../format.js';

import { isSingular, t } from '../i18n/index.js';

// Session notices and capture health box (W1). Breu's bubble disappears in seconds.
// Here the notice stays until resolved or dismissed, with a button to resolve it.
import { computed, inject, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { BellIcon, XMarkIcon } from '@heroicons/vue/24/outline';
import { captureView, hasTooltipReason, REASONS } from '../capture.js';
import { useDialog } from './dialog.js';
import { ENGINE_WAIT } from '../engineTexts.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
const props = defineProps({
  // state.notices: { open, items: [{ id, at, phase, reason, action, run, count }] }
  notices: { type: Object, default: null },
  // capture_health response: { session, week } (or null until it arrives).
  health: { type: Object, default: null },
  sessionId: { type: Number, default: null },
  buttonClass: { type: [String, Array], default: '' },
});
const emit = defineEmits(['request-health', 'open-run', 'dismiss']);

const SEEN_KEY = 'truediv.noticesSeen';
const open = ref(false);
const panel = ref(null);
const button = ref(null);
const seen = ref(JSON.parse(localStorage.getItem(SEEN_KEY) || '{}'));
const items = computed(() => props.notices?.items || []);
const seenAt = computed(() => seen.value[props.sessionId] || '');
const unseen = computed(() => items.value.filter((item) => (item.at || '') > seenAt.value).length);

const heading = ref(null);
async function toggle() {
  open.value = !open.value;
  if (!open.value) return;
  emit('request-health');
  markSeen();
  await nextTick();
  heading.value?.focus(); // Keyboard focus moves into the panel and returns to the bell when it closes.
}
function close() {
  if (!open.value) return;
  open.value = false;
  button.value?.focus();
}
function markSeen() {
  const latest = items.value.reduce((max, item) => ((item.at || '') > max ? item.at : max), seenAt.value);
  seen.value = { ...seen.value, [props.sessionId]: latest };
  localStorage.setItem(SEEN_KEY, JSON.stringify(seen.value));
}
// With the panel open, new notices come in already marked as seen.
watch(items, () => open.value && markSeen());
useDialog(panel, { close, modal: () => false, returnTo: () => button.value });
function onOutside(event) {
  if (open.value && !panel.value?.contains(event.target) && !button.value?.contains(event.target)) open.value = false;
}
window.addEventListener('pointerdown', onOutside, true);
onBeforeUnmount(() => window.removeEventListener('pointerdown', onOutside, true));

const what = (code) => REASONS[code]?.[0] || code;
const todo = (code) => REASONS[code]?.[1] || t('dashboard.noticesButton.openInventoryHideout');
const tooltipView = (item) =>
  hasTooltipReason(item) && (item.phase === 'base' || item.reason === 'tooltip_partial')
    ? captureView({ ...item, return_pending: item.action === 'wait' })
    : null;
function title(item) {
  if (item.phase === 'cells')
    return `${item.count} ${isSingular(item.count) ? t('dashboard.noticesButton.unreadItem') : t('dashboard.noticesButton.unreadItems')}`;
  const tries = item.attempts > 1 ? ' ' + t('dashboard.noticesButton.attempts', { count: item.attempts }) : '';
  if (item.phase === 'failed') return t('dashboard.noticesButton.entryReturnWithoutValidCapture', { value1: what(item.reason), tries });
  if (item.phase === 'pending' && item.reason === 'return_unproven') return captureView(item).short;
  const tooltip = tooltipView(item);
  if (tooltip) return tooltip.short;
  if (item.phase === 'base') return t('dashboard.noticesButton.entryCaptureNeedsReview', { value1: what(item.reason) });
  return item.run
    ? t('dashboard.noticesButton.returnCapturePending', { value1: what(item.reason) })
    : t('dashboard.noticesButton.incompleteBaseline', { value1: what(item.reason) });
}
const ACTIONS = {
  get base() {
    return t('dashboard.noticesButton.chooseBaseline');
  },
  get label() {
    return t('dashboard.noticesButton.labelItems');
  },
};
function hint(item) {
  if (item.phase === 'pending' && item.reason === 'relog_return') return todo(item.reason);
  if (item.phase === 'pending' && item.reason === 'return_unproven') return captureView(item).detail;
  if (item.phase === 'failed' && item.reason === 'relog_abandoned') return todo(item.reason);
  if (item.phase === 'failed') return t('dashboard.noticesButton.nextCaptureHint', { value1: t('dashboard.noticesButton.openInventoryHideout') });
  const tooltip = tooltipView(item);
  if (tooltip) return tooltip.detail;
  if (item.action === 'wait') return t('dashboard.noticesButton.clearsNextCompleteCapture', { value1: todo(item.reason) });
  if (item.phase === 'base' && item.action === 'after_map') return t('dashboard.noticesButton.chooseEntryBaselineAfterMap');
  if (item.phase === 'base' && item.action === 'base') return t('dashboard.noticesButton.chooseEntryBaseline');
  if (item.phase === 'cells') return t('dashboard.noticesButton.identifyItemEachCropCorrectMap');
  return t('dashboard.noticesButton.nextCaptureHint', { value1: todo(item.reason) });
}
function act(item) {
  open.value = false;
  emit('open-run', item.run, item.action);
}

const pct = (summary) => (summary?.rate == null ? null : Math.round(summary.rate * 100));
const healthLine = (summary, label) =>
  summary?.returns
    ? t('dashboard.noticesButton.returnsFullyCaptured', { label, clean: summary.clean, returns: summary.returns, value4: pct(summary) })
    : t('dashboard.noticesButton.returnsYet', { label });
// The card disappears when the week is healthy (≥ 98% with enough returns). Only the short sentence remains.
const healthy = computed(() => props.health?.week?.healthy);
const reasons = computed(() => (props.health?.session?.returns ? props.health.session.reasons : props.health?.week?.reasons) || []);
</script>

<template>
  <span class="relative no-drag">
    <button
      ref="button"
      :class="[buttonClass, 'relative', open && 'text-white bg-white/10']"
      :title="
        unseen
          ? `${unseen} ${isSingular(unseen) ? t('dashboard.noticesButton.newNotice') : t('dashboard.noticesButton.newNotices')}`
          : t('dashboard.noticesButton.noticesInventoryCaptures')
      "
      :aria-label="unseen ? t('dashboard.noticesButton.newCount', { unseen }) : t('dashboard.noticesButton.noticesInventoryCaptures')"
      :aria-expanded="open"
      @click="toggle"
    >
      <BellIcon class="w-[18px] h-[18px]" />
      <span
        v-if="unseen"
        class="absolute -top-0.5 -right-0.5 min-w-4 h-4 px-1 rounded-full bg-amber-400 text-ink text-[10px] font-bold leading-4 text-center"
        aria-hidden="true"
        >{{ unseen > 9 ? '9+' : unseen }}</span
      >
    </button>
    <div
      v-if="open"
      ref="panel"
      role="dialog"
      :aria-label="t('dashboard.noticesButton.sessionNotices')"
      class="absolute right-0 top-10 z-[58] w-[400px] max-w-[calc(100vw-24px)] max-h-[70vh] flex flex-col rounded-xl bg-ink ring-1 ring-white/10 shadow-2xl overflow-hidden"
    >
      <header class="flex items-center justify-between h-11 pl-4 pr-2 border-b border-white/[0.06] shrink-0">
        <h2 ref="heading" tabindex="-1" class="text-[14px] font-semibold text-slate-100 focus:outline-none">
          {{ t('dashboard.noticesButton.sessionNotices') }}
        </h2>
        <button
          class="w-8 h-8 rounded-md flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10"
          :title="t('dashboard.drawer.closeEsc')"
          :aria-label="t('dashboard.dashboardCloseDialog.close')"
          @click="close"
        >
          <XMarkIcon class="w-4 h-4" />
        </button>
      </header>
      <div class="flex-1 min-h-0 overflow-y-auto">
        <section class="px-4 py-3 flex flex-col gap-2 border-b border-white/[0.06]" :aria-label="t('dashboard.noticesButton.inventoryCaptures')">
          <h3 class="text-[12px] font-semibold text-slate-200">{{ t('dashboard.noticesButton.inventoryCaptures') }}</h3>
          <p v-if="!health" class="text-[12px] text-slate-300">{{ waitText(t('dashboard.lootPanel.loading')) }}</p>
          <template v-else-if="healthy && !health.session.reasons.length">
            <p class="text-[13px] text-emerald-200">
              {{ t('dashboard.noticesButton.capturesDateReturnsCapturedLastDays', { clean: health.week.clean, returns: health.week.returns }) }}
            </p>
          </template>
          <template v-else>
            <p class="text-[13px] text-slate-200">{{ healthLine(health.session, t('dashboard.noticesButton.session')) }}</p>
            <p class="text-[12px] text-slate-300">{{ healthLine(health.week, t('dashboard.noticesButton.lastDays')) }}</p>
            <ul v-if="reasons.length" class="flex flex-col gap-1.5 mt-1" :aria-label="t('dashboard.noticesButton.mostCommonReasons')">
              <li v-for="r in reasons" :key="r.code" class="text-[12px] leading-snug text-slate-300">
                <span class="text-slate-100">{{ what(r.code) }}</span> <span class="font-mono text-slate-300">({{ r.count }}×)</span> ·
                {{ todo(r.code) }}
              </li>
            </ul>
          </template>
        </section>
        <ul v-if="items.length" class="flex flex-col divide-y divide-white/[0.05]" :aria-label="t('dashboard.noticesButton.notices')">
          <li v-for="item in items" :key="item.id" class="flex items-start gap-3 px-4 py-3">
            <span class="w-11 shrink-0 font-mono text-[12px] text-slate-300 pt-px">{{ clock(item.at) }}</span>
            <div class="flex-1 min-w-0 flex flex-col gap-1">
              <p class="text-[13px] leading-snug text-slate-100">
                {{ title(item) }}<span v-if="item.run?.name" class="text-slate-300"> · {{ item.run.name }}</span>
              </p>
              <p class="text-[12px] leading-snug text-slate-300">{{ hint(item) }}</p>
              <button
                v-if="ACTIONS[item.action] && item.run"
                class="self-start mt-1 h-7 px-2.5 rounded-md text-[12px] font-medium bg-gold/20 text-gold hover:bg-gold/30"
                @click="act(item)"
              >
                {{ ACTIONS[item.action] }}
              </button>
            </div>
            <button
              class="w-7 h-7 shrink-0 rounded-md flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10"
              :title="t('dashboard.noticesButton.dismiss')"
              :aria-label="t('dashboard.noticesButton.dismissOne', { value1: title(item) })"
              @click="emit('dismiss', item.id)"
            >
              <XMarkIcon class="w-4 h-4" />
            </button>
          </li>
        </ul>
        <p v-else class="px-4 py-6 text-center text-[13px] text-slate-300">{{ t('dashboard.noticesButton.noticesSession') }}</p>
      </div>
    </div>
  </span>
</template>
