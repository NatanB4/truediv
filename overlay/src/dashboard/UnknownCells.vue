<script setup>
import { engineMessageText } from '../engineTexts.js';
import { t } from '../i18n/index.js';

import { computed, inject, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { CheckIcon, NoSymbolIcon } from '@heroicons/vue/16/solid';
import { div } from '../format.js';
import { CELL_REPLY, createCellReview, waystoneLevels } from './cellReview.js';
import { createClickGuard } from './clickGuard.js';
import ItemPicker from './ItemPicker.vue';

// Unread items in a map: crop of each cell and click to correct.
// "This is…" picks from the catalog (counts toward this map's loot). "Doesn't count" dismisses the notice.
const props = defineProps({
  cells: { type: Array, default: () => [] },
  catalog: { type: Array, default: () => [] },
  maxQuantity: { type: Number, default: null },
});
const emit = defineEmits(['command', 'refresh', 'need-catalog']);
const reply = inject(CELL_REPLY, ref(null));

const open = ref(null); // ID of the cell being edited.
const itemId = ref('');
const stackQuantity = ref(1);
const editor = ref(null);
const trigger = ref(null);
const waiting = ref(false);
const feedback = ref(null);
const error = computed(() => (feedback.value ? engineMessageText(feedback.value.event) || t(feedback.value.key) : ''));
const guard = createClickGuard();
const review = createCellReview({
  send: (...args) => emit('command', ...args),
  onTimeout: () => {
    waiting.value = false;
    feedback.value = { key: 'dashboard.maps.cells.truedivDidnTRespondCheckCell' };
    emit('refresh');
  },
});
onBeforeUnmount(review.close);
watch(reply, (message) => {
  if (!review.answer(message)) return;
  waiting.value = false;
  if (message.type === 'error') feedback.value = { event: message, key: 'dashboard.maps.cells.couldSaveReview' };
  else {
    open.value = null;
    emit('refresh');
  }
});

const current = computed(() => props.cells.find((cell) => cell.id === open.value) || null);
const pending = computed(() => props.cells.filter((cell) => cell.status === 'pending').length);
const levels = computed(() => waystoneLevels(props.catalog));
const levelChosen = computed(() => levels.value.find((item) => item.id === itemId.value));
const chosen = computed(() => props.catalog.find((item) => item.id === itemId.value) || null);
const single = computed(() => current.value?.waystone || chosen.value?.stackable === false);
const notStackable = () => t('dashboard.maps.cells.itemDoesStack');
const suggestedQuantity = (cell) => (cell.quantity === null ? '' : cell.quantity || 1);
const quantity = computed({
  get: () => (single.value ? 1 : stackQuantity.value),
  set: (value) => (stackQuantity.value = value),
});
const needsQuantity = computed(() => current.value?.quantity === null && !single.value);
const consumptionSide = computed(() => current.value?.consumption_side);
const stackSide = computed(() => current.value?.stack_side);
const stackLabel = computed(() => stackSide.value || (needsQuantity.value && current.value?.item_id && !consumptionSide.value));
const beforeQuantity = computed(() => (current.value?.item_id === itemId.value ? current.value.before_quantity : null));
const singleWithStack = computed(() => single.value && current.value?.quantity > 1);
const validQuantity = computed(() => Number.isInteger(quantity.value) && quantity.value >= 1 && quantity.value <= props.maxQuantity);
const valid = computed(() => {
  if (current.value?.waystone) return !!levelChosen.value;
  if (consumptionSide.value && (current.value.consumption_legacy || itemId.value !== current.value.item_id)) return false;
  if (stackSide.value || current.value?.confidence_only) return itemId.value === current.value.item_id && validQuantity.value;
  return !!chosen.value && validQuantity.value;
});
const consumptionTotal = computed(() => current.value.consumption_read_quantity + current.value.consumption_labeled_quantity + quantity.value);
const quantityError = computed(() => {
  if (!chosen.value || validQuantity.value) return '';
  if (props.maxQuantity == null) return t('dashboard.maps.cells.waitingEngineSQuantityLimit');
  if (needsQuantity.value && quantity.value === '') return '';
  return t('dashboard.maps.cells.quantityMustBeWholeNumber', { maxQuantity: props.maxQuantity });
});

async function edit(cell, event) {
  if (waiting.value || guard.blocked()) return;
  if (open.value === cell.id) {
    open.value = null;
    return;
  }
  open.value = cell.id;
  trigger.value = event.currentTarget;
  feedback.value = null;
  itemId.value = cell.item_id || '';
  stackQuantity.value = suggestedQuantity(cell);
  emit('need-catalog');
  await nextTick();
  editor.value?.querySelector(cell.item_id ? 'input[type="number"]' : 'select, input')?.focus();
}

async function escape(event) {
  if (open.value == null) return;
  event.preventDefault();
  event.stopPropagation();
  if (waiting.value) return;
  open.value = null;
  await nextTick();
  trigger.value?.focus();
}

function submit(command, payload) {
  if (waiting.value || !current.value) return;
  feedback.value = null;
  waiting.value = review.submit(command, { id: current.value.id, ...payload });
}

function confirm() {
  if (!valid.value) return;
  submit('cell_label', { item_id: itemId.value, quantity: quantity.value });
}
function dismiss() {
  if (waiting.value || guard.blocked()) return;
  const ok = window.confirm(t(stackSide.value ? 'dashboard.maps.cells.excludeStackFromEntry' : 'dashboard.maps.cells.markCellExcludedProfitUndoReview'));
  guard.hold();
  if (ok) submit('cell_dismiss', { confirm: true });
}
function restore() {
  submit('cell_restore');
}
// The cell disappears or changes state (label saved): the editor closes.
watch(
  () => current.value?.status,
  (status, before) => {
    if (!waiting.value && before && status !== before) open.value = null;
  },
);

const label = (cell) => {
  const name =
    cell.status === 'labeled'
      ? cell.label.name
      : cell.waystone
        ? t('dashboard.maps.cells.waystone')
        : (cell.name ??
          (cell.status === 'pending' && cell.quantity === null ? t('dashboard.maps.cells.quantityPending') : t('dashboard.maps.cells.unreadItem')));
  const entry = t('dashboard.maps.cells.entryLabel', {
    name,
    stack: cell.quantity > 1 ? t('dashboard.maps.cells.stack', { quantity: cell.quantity }) : '',
    entry: cell.entry,
  });
  const base = cell.stack_side ? `${entry}. ${stackMoment(cell.stack_side)}` : entry;
  if (cell.status === 'labeled') return t('dashboard.maps.cells.labeled', { base, name: cell.label.name, quantity: cell.label.quantity });
  if (cell.status === 'dismissed') return t('dashboard.maps.cells.markedExcluded', { base });
  if (cell.waystone) return t('dashboard.maps.cells.priceClickConfirmTier', { base });
  if (cell.consumption_side) return t('dashboard.maps.cells.confirmConsumptionTotal', { base, value2: consumptionMoment(cell.consumption_side) });
  return cell.item_id ? t('dashboard.maps.cells.clickConfirmQuantity', { base }) : t('dashboard.maps.cells.clickIdentifyItem', { base });
};
const consumptionMoment = (side) => (side === 'previous' ? t('dashboard.maps.cells.previousCapture') : t('dashboard.maps.cells.enteringMap'));
const stackMoment = (side) => (side === 'base' ? t('dashboard.maps.cells.stackBase') : t('dashboard.maps.cells.stackReturn'));
const price = (unit) => (unit == null ? '?' : `${div(unit)} Div`);
const tile =
  'relative w-12 h-12 rounded-md ring-1 overflow-hidden transition-[box-shadow,opacity] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold/70';
const button = 'h-8 px-3 rounded-md text-[12px] font-medium transition-colors disabled:opacity-40 disabled:cursor-not-allowed';
</script>

<template>
  <div class="flex flex-col gap-2" @keydown.esc="escape">
    <div class="flex items-baseline justify-between gap-2">
      <h3 class="text-[12px] font-semibold text-slate-200">{{ t('dashboard.maps.cells.labelItems') }}</h3>
      <span class="text-[11px] text-slate-300">{{ pending ? t('dashboard.maps.cells.review', { pending }) : t('dashboard.maps.cells.allReviewed') }}</span>
    </div>
    <ul class="flex flex-wrap gap-2" :aria-label="t('dashboard.maps.cells.cropsUnreadCells')">
      <li v-for="cell in cells" :key="cell.id">
        <button
          :class="[
            tile,
            open === cell.id
              ? 'ring-2 ring-gold/70'
              : cell.status === 'pending'
                ? 'ring-amber-400/50 hover:ring-amber-300'
                : 'ring-white/10 hover:ring-white/30',
            cell.status === 'dismissed' && 'opacity-45',
          ]"
          data-focus="unread-cell"
          :aria-label="label(cell)"
          :title="label(cell)"
          :aria-expanded="open === cell.id"
          :disabled="waiting"
          @click="edit(cell, $event)"
        >
          <img v-if="cell.image" :src="cell.image" alt="" class="w-full h-full object-cover" />
          <span v-else class="w-full h-full flex items-center justify-center text-[11px] text-slate-300">?</span>
          <span
            v-if="(cell.waystone || cell.quantity === null) && cell.status === 'pending' && cell.image"
            class="absolute inset-x-0 bottom-0 h-4 bg-black/70 text-[11px] font-semibold text-amber-200"
            >?</span
          >
          <span v-if="cell.quantity > 1" class="absolute right-0.5 top-0.5 px-1 rounded bg-black/70 font-mono text-[11px] leading-tight text-slate-100">{{
            cell.quantity
          }}</span>
          <span
            v-if="cell.status === 'labeled'"
            class="absolute inset-x-0 bottom-0 flex items-center justify-center gap-1 h-4 bg-emerald-500/85 text-[11px] font-semibold text-white"
          >
            <CheckIcon class="w-3 h-3" aria-hidden="true" />
          </span>
          <span v-else-if="cell.status === 'dismissed'" class="absolute inset-x-0 bottom-0 flex items-center justify-center h-4 bg-slate-700/90 text-white">
            <NoSymbolIcon class="w-3 h-3" aria-hidden="true" />
          </span>
        </button>
      </li>
    </ul>

    <div v-if="current" ref="editor" class="flex flex-col gap-2 rounded-lg bg-black/25 ring-1 ring-white/[0.08] p-3" role="group" :aria-label="label(current)">
      <template v-if="current.status === 'pending'">
        <div v-if="current.waystone" class="flex flex-col gap-1">
          <div class="flex items-baseline justify-between gap-2">
            <span class="text-[12px] font-semibold text-slate-200">{{ current.name }}</span>
            <span class="font-mono text-[12px] text-amber-200" :aria-label="t('dashboard.maps.cells.pricePending')">{{ price(current.unit) }}</span>
          </div>
          <label class="text-[11px] text-slate-300" :for="`level-${current.id}`">{{ t('dashboard.maps.cells.waystoneTier') }}</label>
          <select
            :id="`level-${current.id}`"
            v-model="itemId"
            :disabled="waiting || !levels.length"
            class="h-8 rounded-md bg-slate-900 ring-1 ring-white/10 px-2 text-[12px] text-slate-100 focus:outline-none focus:ring-gold/60 disabled:opacity-60"
          >
            <option value="" disabled>
              {{
                levels.length
                  ? t('dashboard.maps.cells.chooseTier')
                  : catalog.length
                    ? t('dashboard.maps.cells.tiersCatalog')
                    : t('dashboard.maps.cells.waitingCatalog')
              }}
            </option>
            <option v-for="item in levels" :key="item.id" :value="item.id">{{ t('dashboard.maps.cells.tier', { level: item.level }) }}</option>
          </select>
        </div>
        <fieldset v-else :disabled="waiting" class="flex items-center gap-2">
          <img
            v-if="current.image"
            :src="current.image"
            :alt="t('dashboard.maps.cells.cellCrop')"
            class="w-10 h-10 rounded object-cover ring-1 ring-white/10 shrink-0"
          />
          <div class="flex-1 min-w-0">
            <template v-if="stackSide || current.confidence_only">
              <p v-if="stackSide" class="mb-1 text-[11px] text-slate-300">{{ stackMoment(stackSide) }}</p>
              <span class="text-[12px] text-slate-200">{{ current.name }}</span>
            </template>
            <template v-else>
              <label class="block mb-1 text-[11px] text-slate-300" :for="`item-${current.id}`">{{ t('dashboard.maps.cells.thisIs') }}</label>
              <ItemPicker v-model="itemId" :catalog="catalog" :input-id="`item-${current.id}`" />
            </template>
          </div>
          <div class="w-20 shrink-0">
            <label class="block mb-1 text-[11px] text-slate-300" :for="`qty-${current.id}`">{{ t('dashboard.maps.cells.quantity') }}</label>
            <input
              :id="`qty-${current.id}`"
              v-model.number="quantity"
              type="number"
              min="1"
              :max="maxQuantity"
              step="1"
              :disabled="single"
              :title="single ? notStackable() : undefined"
              class="w-full h-8 rounded-md bg-black/30 ring-1 ring-white/10 px-2 font-mono text-[12px] text-slate-100 focus:outline-none focus:ring-gold/60 disabled:opacity-60 disabled:cursor-not-allowed"
              @keydown.enter.prevent="confirm"
            />
          </div>
        </fieldset>
        <p :class="quantityError || needsQuantity || singleWithStack ? 'text-[12px] leading-snug text-amber-300' : 'sr-only'" role="status">
          <template v-if="quantityError">{{ quantityError }}</template>
          <template v-else-if="current.consumption_legacy">{{ t('dashboard.maps.cells.oldCaptureDoesnTSubtotalNeeded') }}</template>
          <template v-else-if="consumptionSide">
            {{
              t('dashboard.maps.cells.enterStackQuantityCropAlreadyRead', {
                name: current.name,
                value2: consumptionMoment(consumptionSide),
                consumption_read_quantity: current.consumption_read_quantity,
              })
            }}
            <template v-if="current.consumption_labeled_quantity">
              {{ t('dashboard.maps.cells.alreadyConfirmed', { consumption_labeled_quantity: current.consumption_labeled_quantity }) }}
            </template>
            <template v-if="validQuantity"> {{ t('dashboard.maps.cells.totalStack', { consumptionTotal }) }} </template>
            <template v-if="current.consumption_peer_quantity != null">
              {{ t('dashboard.maps.cells.otherCapture', { consumption_peer_quantity: current.consumption_peer_quantity }) }}
            </template>
          </template>
          <template v-else-if="needsQuantity">
            {{
              current.name
                ? beforeQuantity == null
                  ? stackSide || current.confidence_only
                    ? ''
                    : t('dashboard.maps.cells.confirmedItem', { name: chosen?.name ?? current.name })
                  : t('dashboard.maps.cells.confirmedItemWithPrevious', { name: chosen?.name ?? current.name, previous: beforeQuantity })
                : t('dashboard.maps.cells.quantityConfirm')
            }}
            {{ t(stackLabel ? 'dashboard.maps.cells.enterHowManyUnitsIncludeLoot' : 'dashboard.maps.cells.enterLootQuantity') }}
          </template>
          <span v-if="singleWithStack" class="block">{{ t('dashboard.maps.cells.cropShowsStackCheckItemCorrect', { quantity: current.quantity }) }}</span>
        </p>
        <div class="flex items-center justify-end gap-2">
          <button :class="[button, 'text-slate-300 hover:bg-white/[0.06]']" :disabled="waiting || !!consumptionSide" @click="dismiss">
            {{ t('dashboard.maps.cells.exclude') }}
          </button>
          <button :class="[button, 'bg-gold/90 text-ink hover:bg-gold']" :disabled="waiting || !valid" @click="confirm">
            {{
              waiting
                ? t('dashboard.maps.cells.saving')
                : current.waystone
                  ? t('dashboard.maps.cells.confirmTier')
                  : consumptionSide || stackLabel
                    ? t('dashboard.maps.cells.confirmQuantity')
                    : t('dashboard.maps.cells.addLoot')
            }}
          </button>
        </div>
      </template>
      <div v-else class="flex items-center justify-between gap-2">
        <span class="flex items-center gap-2 min-w-0 text-[12px] text-slate-200">
          <template v-if="current.status === 'labeled'">
            <img v-if="current.label.icon" :src="current.label.icon" alt="" class="w-5 h-5 object-contain" />
            <span class="truncate">{{ current.label.name }}</span>
            <span class="font-mono text-slate-300">×{{ current.label.quantity }}</span>
            <span v-if="current.waystone" class="font-mono text-slate-300">{{ price(current.label.unit) }}</span>
          </template>
          <span v-else class="text-slate-300">{{ t('dashboard.maps.cells.markedExcluded2') }}</span>
        </span>
        <button
          :class="[button, 'text-slate-300 hover:bg-white/[0.06]']"
          :disabled="waiting || current.consumption_legacy"
          :title="current.consumption_legacy ? t('dashboard.maps.cells.oldCaptureDoesnTSubtotalNeeded') : undefined"
          @click="restore"
        >
          {{ t('dashboard.maps.uniques.undo') }}
        </button>
      </div>
      <p v-if="error" class="text-[11px] text-amber-200" role="alert">{{ error }}</p>
    </div>
  </div>
</template>
