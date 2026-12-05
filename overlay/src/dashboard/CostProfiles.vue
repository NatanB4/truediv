<script setup>
import { displayNumber, t } from '../i18n/index.js';

import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { CheckCircleIcon, PencilSquareIcon, PlusIcon, TrashIcon, XMarkIcon } from '@heroicons/vue/24/outline';
import { div } from '../format.js';
import { cacheCatalog as onlyCache, componentPrice, componentUnpriced, costUnpricedText, tabletKey, usesLeft } from '../costs.js';
import { COST_LIMITS, componentNeedsFix, lineTotal } from '../costs.js';
import ItemPicker from './ItemPicker.vue';
import CostNumberField from './CostNumberField.vue';
import { useDialog, useBackdrop } from './dialog.js';
import { createPending } from './clickGuard.js';
import { engineMessageText } from '../engineTexts.js';

// Cost profiles: the active profile applies to each new map (price locked on entry).
const props = defineProps({
  profiles: { type: Array, default: () => [] },
  active: { type: Number, default: null },
  catalog: { type: Array, default: () => [] },
  // Expanded catalog (scope "label"): only tablets and waystones become cached prices.
  cacheCatalog: { type: Array, default: () => [] },
  exaltedPerDivine: { type: Number, default: 0 },
  // Strategy being deleted (id), or false.
  deleting: { type: [Number, Boolean], default: false },
  saveReply: { type: Object, default: null },
});
const emit = defineEmits(['close', 'save', 'delete', 'activate', 'tablet-new']);
const backdrop = useBackdrop(() => emit('close'));

const KINDS = computed(() => [
  ['catalog', t('dashboard.costProfiles.catalogItem')],
  ['manual', t('dashboard.costProfiles.manualPrice')],
  ['tablet', t('dashboard.costProfiles.tabletUses')],
]);
const draft = ref(null);
const checked = ref(false);
const requestId = ref(null);
let creationId = null;
const error = ref(null);
const pending = createPending({
  onTimeout() {
    requestId.value = null;
    error.value = { key: 'dashboard.costProfiles.saveUnconfirmed' };
  },
});
onBeforeUnmount(pending.done);
// Esc closes, Tab is trapped, and focus goes back to its origin, as in other dialogs.
const panel = ref(null);
useDialog(panel, { close: () => emit('close') });
const byId = computed(() => new Map(props.catalog.map((item) => [item.id, item])));
const quotes = computed(() => onlyCache(props.cacheCatalog));
const quoteById = computed(() => new Map(quotes.value.map((item) => [item.id, item])));
// Tablets for each profile, with the uses the current tablet has left (engine: uses_spent).
const tablets = (profile) => profile.components.filter((c) => c.kind === 'tablet');

function blank(kind = 'manual') {
  if (kind === 'catalog') return { kind, item_id: '', quantity: 1 };
  const label = kind === 'tablet' ? t('dashboard.costProfiles.tabletLabel') : t('dashboard.costProfiles.waystoneLabel');
  return { kind, label, price: '', unit: 'ex', quantity: 1, uses: 10 };
}
function edit(profile) {
  creationId = null;
  checked.value = false;
  error.value = null;
  draft.value = profile
    ? { id: profile.id, name: profile.name, components: profile.components.map((c) => ({ ...c })) }
    : { id: null, name: '', components: [blank('manual')] };
}
// The deleted strategy takes the focused button with it: focus moves to the delete button in the next row (or the previous one), or to
// "New strategy" if it was the last one.
const trashButtons = {};
const newButton = ref(null);
watch(
  () => props.profiles.map((profile) => profile.id),
  async (ids, before) => {
    const index = before.findIndex((id) => !ids.includes(id));
    if (index < 0 || !trashButtons[before[index]]?.contains(document.activeElement)) return;
    const next = ids[Math.min(index, ids.length - 1)];
    await nextTick();
    (trashButtons[next] || newButton.value)?.focus();
  },
  { flush: 'pre' },
);
function changeKind(index, kind) {
  error.value = null;
  draft.value.components[index] = blank(kind);
}
// Draft row cost. An invalid amount cannot contribute to the estimate.
function lineCost(component) {
  if (invalidAmounts(component)) return null;
  if (component.kind === 'catalog') return lineTotal(byId.value.get(component.item_id)?.value_divine || 0, Number(component.quantity) || 0);
  const { perUse } = componentPrice(component, quoteById.value, props.exaltedPerDivine);
  return lineTotal(perUse, Number(component.quantity) || 0);
}
// A catalog item is valid only when chosen from the list. The engine would reject it otherwise.
const missingItem = computed(() => draft.value?.components.some((c) => c.kind === 'catalog' && !c.item_id));
const canSave = computed(() => draft.value && draft.value.name.trim() && !missingItem.value);
const draftTotal = computed(() => (draft.value ? draft.value.components.reduce((sum, c) => sum + (lineCost(c) ?? 0), 0) : 0));
// No price available now (catalog item, or price in exalted with no Ex/Div rate): excluded from the cost, rather than costing 0.
const lineUnpriced = (component) => invalidAmounts(component) || componentUnpriced(component, byId.value, quoteById.value, props.exaltedPerDivine);
const draftUnpriced = computed(() => (draft.value ? draft.value.components.filter(lineUnpriced).length : 0));

function invalidAmounts(component) {
  return Boolean(fieldIssue(component, 'quantity') || (component.kind !== 'catalog' && fieldIssue(component, 'price')));
}

function fieldIssue(component, field) {
  if (field === 'quantity') {
    if (!Number.isFinite(component.quantity) || component.quantity < 1) return { code: 'engine.cost.quantity_minimum' };
    if (component.quantity > COST_LIMITS.quantity) {
      return { code: 'engine.cost.number_limit', params: { field, limit: COST_LIMITS.quantity, unit: '' } };
    }
    return null;
  }
  if (component.price == null || component.price === '') return { code: 'engine.cost.price_required' };
  if (!Number.isFinite(component.price)) return { code: 'engine.cost.number_required', params: { field } };
  if (component.price < 0) return { code: 'engine.cost.number_negative', params: { field } };
  const limit = COST_LIMITS.price[component.unit] ?? COST_LIMITS.price.div;
  if (component.price >= limit) return { code: 'engine.cost.price_limit', params: { limit, unit: component.unit } };
  const rate = props.exaltedPerDivine;
  if (component.unit === 'ex' && Number.isFinite(rate) && rate > 0 && component.price / rate >= COST_LIMITS.price.div) {
    return { code: 'engine.cost.price_limit', params: { limit: COST_LIMITS.price.div, unit: 'div' } };
  }
  return null;
}
function fieldError(component, index, field) {
  const local = checked.value && fieldIssue(component, field);
  return engineMessageText(local || (error.value?.component_index === index && error.value.field === field ? error.value : null));
}
const saveError = computed(() => {
  if (!error.value || (error.value.component_index != null && error.value.field)) return '';
  return error.value.key ? t(error.value.key) : engineMessageText(error.value);
});
const COST_FIELDS = ['kind', 'label', 'price', 'unit', 'item_id', 'quantity', 'uses'];
watch(
  () => props.saveReply,
  (reply) => {
    if (!requestId.value || reply?.profile_request_id !== requestId.value) return;
    pending.done();
    requestId.value = null;
    if (reply.code === 'engine.cost.profile_saved') {
      draft.value = null;
      return;
    }
    const field =
      reply.params?.field ??
      { 'engine.cost.price_limit': 'price', 'engine.cost.price_required': 'price', 'engine.cost.quantity_minimum': 'quantity' }[reply.code];
    error.value = { ...reply, field };
  },
);
function save() {
  if (!canSave.value || requestId.value) return;
  checked.value = true;
  error.value = null;
  if (draft.value.components.some(invalidAmounts)) return;
  const components = draft.value.components.map((component) =>
    Object.fromEntries(
      COST_FIELDS.flatMap((field) => {
        const value = component[field];
        return typeof value === 'string' || typeof value === 'number' ? [[field, value]] : [];
      }),
    ),
  );
  pending.start();
  requestId.value = globalThis.crypto.randomUUID();
  if (draft.value.id == null) creationId ??= globalThis.crypto.randomUUID();
  emit('save', {
    id: draft.value.id,
    profile: { name: draft.value.name, components },
    profile_request_id: requestId.value,
    ...(creationId && { profile_creation_id: creationId }),
  });
}
const input = 'h-8 rounded-md bg-black/30 ring-1 ring-white/10 px-2 text-[12px] text-slate-100 focus:outline-none focus:ring-gold/60';
</script>

<template>
  <div class="absolute inset-0 z-50 flex justify-end bg-black/50" @mousedown="backdrop.mousedown" @mouseup="backdrop.mouseup" @click="backdrop.click">
    <aside
      ref="panel"
      role="dialog"
      aria-modal="true"
      :aria-label="t('dashboard.costProfiles.strategiesEntryCosts')"
      class="w-[560px] h-full flex flex-col bg-ink ring-1 ring-white/10 shadow-2xl"
    >
      <header class="flex items-center justify-between h-12 pl-4 pr-2 border-b border-white/[0.06]">
        <h2 class="text-[14px] font-semibold text-slate-100">{{ t('dashboard.costProfiles.strategiesEntryCosts') }}</h2>
        <button class="w-8 h-8 rounded-md flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10" @click="emit('close')">
          <XMarkIcon class="w-4 h-4" />
        </button>
      </header>

      <div v-if="!draft" class="flex-1 overflow-y-auto p-4 flex flex-col gap-2">
        <p class="text-[12px] text-slate-300 mb-1">
          {{ t('dashboard.costProfiles.activeStrategySetsCostEachNew') }}
        </p>
        <div
          v-for="profile in profiles"
          :key="profile.id"
          :class="[
            'flex items-center gap-2 py-2 pl-3 pr-2 rounded-lg ring-1',
            profile.id === active ? 'bg-gold/[0.07] ring-gold/40' : 'bg-white/[0.03] ring-white/[0.06]',
          ]"
        >
          <button
            :class="['w-6 h-6 rounded-full flex items-center justify-center', profile.id === active ? 'text-gold' : 'text-slate-400 hover:text-slate-300']"
            :title="profile.id === active ? t('dashboard.costProfiles.activeStrategyClickDeactivate') : t('dashboard.costProfiles.activate')"
            @click="emit('activate', profile.id === active ? null : profile.id)"
          >
            <CheckCircleIcon class="w-5 h-5" />
          </button>
          <div class="flex-1 min-w-0">
            <div class="text-[13px] text-slate-100 truncate">{{ profile.name }}</div>
            <div class="text-[11px] text-slate-300 truncate">
              {{ t('dashboard.costProfiles.componentS', { count: profile.components.length, length: displayNumber(profile.components.length) }) }}
            </div>
            <div v-if="profile.invalid || profile.components.some((c) => c.invalid)" class="text-[11px] text-amber-200">
              {{
                profile.components.length
                  ? t('dashboard.costProfiles.savedValueOutRangeEditFix')
                  : t('dashboard.costProfiles.unreadableSavedStrategyDeleteRecreate')
              }}
            </div>
            <div v-for="tablet in tablets(profile)" :key="tabletKey(profile.id, tablet)" class="flex items-center gap-2 text-[11px] text-slate-300">
              <span class="truncate">{{ t('dashboard.costProfiles.usesLeft', { label: tablet.label, value2: usesLeft(tablet), uses: tablet.uses }) }}</span>
              <button
                class="shrink-0 h-6 px-2 rounded ring-1 ring-white/10 hover:bg-white/[0.06]"
                :title="t('dashboard.costProfiles.startedNewTabletUseCountResets')"
                @click="emit('tablet-new', { id: profile.id, key: tabletKey(profile.id, tablet) })"
              >
                {{ t('dashboard.costProfiles.newTablet') }}
              </button>
            </div>
          </div>
          <span class="font-mono text-[13px] text-rose-300" :title="costUnpricedText(profile.cost_unpriced)">
            {{ t('dashboard.costProfiles.div', { value1: div(profile.cost) }) }}<span v-if="profile.cost_unpriced" class="text-amber-200"> +?</span>
          </span>
          <button
            class="w-7 h-7 rounded-md flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10"
            :title="t('dashboard.costProfiles.edit')"
            @click="edit(profile)"
          >
            <PencilSquareIcon class="w-4 h-4" />
          </button>
          <button
            class="w-7 h-7 rounded-md flex items-center justify-center text-slate-400 hover:text-rose-300 hover:bg-rose-500/15 aria-disabled:opacity-50"
            :ref="(el) => (trashButtons[profile.id] = el)"
            :title="deleting === profile.id ? t('dashboard.costProfiles.removing') : t('dashboard.costProfiles.remove')"
            :aria-disabled="deleting !== false || undefined"
            @click="emit('delete', profile.id)"
          >
            <TrashIcon class="w-4 h-4" />
          </button>
        </div>
        <div v-if="!profiles.length" class="py-8 text-center text-[12px] text-slate-300">{{ t('dashboard.costProfiles.strategiesYet') }}</div>
        <button
          ref="newButton"
          class="mt-2 h-9 rounded-lg ring-1 ring-dashed ring-white/15 text-[13px] text-slate-300 hover:bg-white/[0.04] flex items-center justify-center gap-2"
          @click="edit(null)"
        >
          <PlusIcon class="w-4 h-4" />{{ t('dashboard.costProfiles.newStrategy') }}
        </button>
      </div>

      <form v-else class="flex-1 min-h-0 flex flex-col" @submit.prevent="save" @input="error = null">
        <fieldset :disabled="!!requestId" class="flex-1 min-w-0 overflow-y-auto p-4 flex flex-col gap-3">
          <label class="flex flex-col gap-1">
            <span class="label">{{ t('dashboard.costProfiles.name') }}</span>
            <input v-model="draft.name" :class="input" maxlength="60" :placeholder="t('dashboard.costProfiles.eGJuicedT15XeshtBoss')" required />
          </label>
          <div v-for="(component, index) in draft.components" :key="index" class="flex flex-col gap-2 p-3 rounded-lg bg-white/[0.03] ring-1 ring-white/[0.06]">
            <div class="flex items-center gap-2">
              <select :value="component.kind" :class="[input, 'w-40']" @change="changeKind(index, $event.target.value)">
                <option v-for="[kind, label] in KINDS" :key="kind" :value="kind">{{ label }}</option>
              </select>
              <span v-if="componentNeedsFix(component)" class="ml-auto font-mono text-[12px] text-amber-200">{{
                t('dashboard.costProfiles.priceCorrect')
              }}</span>
              <span v-else-if="lineUnpriced(component)" class="ml-auto font-mono text-[12px] text-amber-200">{{ t('dashboard.costProfiles.price') }}</span>
              <span v-else-if="lineCost(component) === null" class="ml-auto font-mono text-[12px] text-amber-200">{{
                t('dashboard.costProfiles.valueTooHigh')
              }}</span>
              <span v-else class="ml-auto font-mono text-[12px] text-rose-300">{{
                t('dashboard.costProfiles.div', { value1: div(lineCost(component)) })
              }}</span>
              <button
                type="button"
                class="w-7 h-7 rounded-md flex items-center justify-center text-slate-400 hover:text-rose-300 hover:bg-rose-500/15"
                @click="
                  draft.components.splice(index, 1);
                  error = null;
                "
              >
                <TrashIcon class="w-4 h-4" />
              </button>
            </div>
            <div v-if="component.kind === 'catalog'" class="flex gap-2">
              <div class="flex-1 flex flex-col gap-1">
                <span class="label">{{ t('dashboard.costProfiles.item') }}</span>
                <ItemPicker v-model="component.item_id" :catalog="catalog" />
              </div>
              <CostNumberField
                v-model="component.quantity"
                class="w-20"
                :label="t('dashboard.costProfiles.qtyMap')"
                :min="1"
                :max="COST_LIMITS.quantity"
                :input-class="input"
                :error="fieldError(component, index, 'quantity')"
                @invalid="checked = true"
              />
            </div>
            <div v-else class="flex gap-2">
              <label class="flex-1 flex flex-col gap-1">
                <span class="label">{{ t('dashboard.costProfiles.name') }}</span>
                <input v-model="component.label" :class="input" maxlength="60" :placeholder="t('dashboard.costProfiles.waystoneT15')" required />
              </label>
              <CostNumberField
                v-model="component.price"
                class="w-24"
                :label="t('dashboard.costProfiles.price2')"
                :min="0"
                :max="COST_LIMITS.price[component.unit] ?? COST_LIMITS.price.div"
                :input-class="input"
                :error="fieldError(component, index, 'price')"
                @invalid="checked = true"
              />
              <label class="w-16 flex flex-col gap-1">
                <span class="label">{{ t('dashboard.costProfiles.currency') }}</span>
                <select v-model="component.unit" :class="input">
                  <option value="ex">ex</option>
                  <option value="div">div</option>
                </select>
              </label>
              <label v-if="component.kind === 'tablet'" class="w-16 flex flex-col gap-1">
                <span class="label">{{ t('dashboard.costProfiles.uses') }}</span>
                <input v-model.number="component.uses" type="number" min="1" :max="COST_LIMITS.uses" step="1" :class="input" />
              </label>
              <CostNumberField
                v-model="component.quantity"
                class="w-16"
                :label="t('dashboard.costProfiles.qty')"
                :min="1"
                :max="COST_LIMITS.quantity"
                :input-class="input"
                :error="fieldError(component, index, 'quantity')"
                @invalid="checked = true"
              />
            </div>
            <div v-if="component.kind !== 'catalog' && quotes.length" class="flex flex-col gap-1">
              <span class="label">{{ t('dashboard.costProfiles.cachedPriceOptional') }}</span>
              <ItemPicker v-model="component.item_id" :catalog="quotes" />
              <span class="text-[11px] text-slate-400">
                {{
                  component.item_id && quoteById.get(component.item_id)?.value_divine > 0
                    ? t('dashboard.costProfiles.usesCachedPricePlaceEnteredPrice')
                    : component.item_id
                      ? t('dashboard.costProfiles.cachedPriceEnteredPriceApplies')
                      : t('dashboard.costProfiles.priceSelectedEnteredPriceApplies')
                }}
              </span>
            </div>
          </div>
          <div class="flex gap-2">
            <button
              v-for="[kind, label] in KINDS"
              :key="kind"
              type="button"
              class="flex-1 h-8 rounded-md ring-1 ring-white/10 text-[12px] text-slate-300 hover:bg-white/[0.05]"
              @click="draft.components.push(blank(kind))"
            >
              + {{ label }}
            </button>
          </div>
        </fieldset>
        <footer class="flex items-center justify-between gap-2 pl-4 pr-3 h-14 border-t border-white/[0.06]">
          <span v-if="saveError" class="text-[12px] text-amber-300" role="alert">{{ saveError }}</span>
          <span v-else-if="missingItem" class="text-[12px] text-amber-300">{{ t('dashboard.costProfiles.chooseItemsCatalogList') }}</span>
          <span v-else class="text-[12px] text-slate-300"
            >{{ t('dashboard.costProfiles.costPerMap') }}
            <span class="font-mono text-[14px] text-rose-300">{{
              draftUnpriced && draftUnpriced === draft.components.length ? '—' : t('dashboard.costProfiles.div', { value1: div(draftTotal) })
            }}</span>
            <span :class="draftUnpriced ? 'ml-2 text-amber-200' : 'sr-only'" role="status">{{
              draftUnpriced ? costUnpricedText(draftUnpriced) : ''
            }}</span></span
          >
          <div class="flex gap-2">
            <button type="button" :disabled="!!requestId" class="h-8 px-3 rounded-md text-[12px] text-slate-300 hover:bg-white/10" @click="draft = null">
              {{ t('dashboard.backupsSection.cancel') }}
            </button>
            <button
              type="submit"
              :disabled="!canSave || !!requestId"
              class="h-8 px-4 rounded-md bg-gold/90 text-ink text-[12px] font-semibold hover:bg-gold disabled:opacity-40 disabled:cursor-not-allowed"
            >
              {{ t('dashboard.costProfiles.save') }}
            </button>
          </div>
        </footer>
      </form>
    </aside>
  </div>
</template>
