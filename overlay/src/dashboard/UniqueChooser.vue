<script setup>
import { t } from '../i18n/index.js';

// Name for a unique the reader could not reliably name ("Unique pending confirmation"): items similar to what the
// reader saw first (they could all be wrong), then a search of the unique catalog. The engine only
// accepts a catalog name. The chosen unique's value goes into map and session profit. The dialog
// only closes after the engine responds. On error the selection stays here, with the reason.
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue';
import { XMarkIcon } from '@heroicons/vue/24/outline';
import { ENGINE_WAIT } from '../engineTexts.js';
import { div } from '../format.js';
import ItemPicker from './ItemPicker.vue';
import { useDialog, useBackdrop } from './dialog.js';

const props = defineProps({
  // Selected map, with `unidentified` (one entry per unnamed piece, from the engine).
  run: { type: Object, required: true },
  // Review catalog (`catalog` with scope "label"). Only uniques are drawn from it here.
  catalog: { type: Array, default: () => [] },
  // Last engine error ({ text, kind }). A new one during submission returns control of the choice to the player.
  lastError: { type: Object, default: null },
  // Engine "Undo" notice ({ text, undo }): the toast is behind the dialog, so undo goes here.
  undoNotice: { type: Object, default: null },
});
const emit = defineEmits(['close', 'choose', 'named', 'undo']);
const waitText = inject(ENGINE_WAIT, (loading) => loading);
const backdrop = useBackdrop(() => emit('close'));

const panel = ref(null);
const closeButton = ref(null);
const titleId = useId();
const textId = useId();
const searchId = useId();
useDialog(panel, { close: () => emit('close') });

const uniques = computed(() => props.catalog.filter((item) => item.id.startsWith('unique:')));
const pieces = computed(() => props.run.unidentified || []);
const index = ref(0);
const piece = computed(() => pieces.value[Math.min(index.value, pieces.value.length - 1)] || null);
const suggestions = computed(() => {
  const byName = new Map(uniques.value.map((item) => [item.name, item]));
  return (piece.value?.candidates || []).map((name) => byName.get(name)).filter(Boolean);
});
// A checked suggestion and search are separate choices: checking a suggestion does not fill in the search field.
const picked = ref('');
const searched = ref('');
const chosen = computed(() => searched.value || picked.value);
const chosenItem = computed(() => uniques.value.find((item) => item.id === chosen.value) || null);
watch(searched, (value) => value && (picked.value = ''));
watch(picked, (value) => value && (searched.value = ''));
function reset() {
  picked.value = '';
  searched.value = '';
}
watch(index, reset);

// Catalog still on its way: show a loading notice, then a failure notice after 10 s.
const LOAD_LIMIT_MS = 10_000;
const timedOut = ref(false);
let loadTimer = null;
onMounted(() => (loadTimer = setTimeout(() => (timedOut.value = true), LOAD_LIMIT_MS)));
onBeforeUnmount(() => clearTimeout(loadTimer));
// Focus where a choice can be made: the first suggestion or, with no suggestions, search.
async function focusPick() {
  await nextTick();
  panel.value?.querySelector('input[name="unique"], [role="combobox"]')?.focus({ preventScroll: true });
}
// Suggestions (or search) arrived while focus was still on the X.
watch(
  () => uniques.value.length,
  (count, before) => {
    if (count && !before && document.activeElement === closeButton.value) focusPick();
  },
);

// Submission: wait for the engine. The piece leaves the list (success), an error arrives, or the time limit passes (the selection stays).
const SAVE_LIMIT_MS = 10_000;
let saveTimer = null;
onBeforeUnmount(() => clearTimeout(saveTimer));
function settle(message = '') {
  clearTimeout(saveTimer);
  saving.value = null;
  error.value = message;
}
// Enter on an unchecked suggestion checks it. On a checked suggestion, it submits (the form default).
function onSuggestionEnter(event, item) {
  if (picked.value === item.id) return;
  event.preventDefault();
  picked.value = item.id;
}
const saving = ref(null); // { count, item_id } while waiting
const error = ref('');
const savedText = ref('');
function submit() {
  if (!chosenItem.value || !piece.value || saving.value) return;
  error.value = '';
  saving.value = { count: pieces.value.length, item_id: chosenItem.value.id, name: chosenItem.value.name };
  emit('choose', { id: piece.value.id, item_id: chosenItem.value.id });
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => settle(t('dashboard.maps.uniques.truedivDidnTRespondCheckEngine')), SAVE_LIMIT_MS);
}
watch(
  () => pieces.value.length,
  (count, before) => {
    if (saving.value && count < saving.value.count) {
      const { item_id, name } = saving.value;
      settle();
      reset();
      index.value = Math.min(index.value, Math.max(count - 1, 0));
      savedText.value = count
        ? t('dashboard.maps.uniques.addedLoot', {
            name,
            value2: count === 1 ? t('dashboard.maps.uniques.oneRemaining') : t('dashboard.maps.uniques.remaining', { count }),
          })
        : '';
      emit('named', { item_id, left: count });
      if (count) focusPick(); // The next piece.
    } else if (!saving.value && savedText.value && count > before) {
      savedText.value = ''; // Undone: the piece is back in the list.
      focusPick();
    }
  },
);
// Undo the last change from this dialog (same as the toast).
const undo = computed(() => (savedText.value && props.undoNotice?.undo?.cmd === 'unique_unidentify' ? props.undoNotice.undo : null));
watch(
  () => props.lastError,
  (value) => {
    if (saving.value && value) settle(value.text);
  },
);

const where = (item) => (item?.row == null ? '' : t('dashboard.maps.uniques.position', { row: item.row + 1, column: item.col + 1 }));
</script>

<template>
  <div
    class="modal absolute inset-0 z-[66] flex items-center justify-center p-6 bg-black/55"
    @mousedown="backdrop.mousedown"
    @mouseup="backdrop.mouseup"
    @click="backdrop.click"
  >
    <form
      ref="panel"
      role="dialog"
      aria-modal="true"
      :aria-labelledby="titleId"
      :aria-describedby="textId"
      class="modal-panel w-[460px] max-w-full min-h-[min(470px,100%)] max-h-full flex flex-col rounded-xl bg-ink ring-1 ring-white/10 shadow-2xl overflow-hidden text-[13px]"
      @submit.prevent="submit"
    >
      <header class="flex items-center justify-between gap-3 pl-5 pr-2 h-12 border-b border-white/[0.06] shrink-0">
        <h2 :id="titleId" class="text-[14px] font-semibold text-slate-100">{{ t('dashboard.maps.uniques.whichUnique') }}</h2>
        <button
          ref="closeButton"
          type="button"
          class="w-8 h-8 rounded-md flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10"
          :title="t('dashboard.drawer.closeEsc')"
          :aria-label="t('dashboard.dashboardCloseDialog.close')"
          @click="emit('close')"
        >
          <XMarkIcon class="w-4 h-4" />
        </button>
      </header>

      <div class="flex-1 min-h-0 overflow-y-auto px-5 py-4 flex flex-col gap-4">
        <p :id="textId" class="text-slate-300">
          {{ t('dashboard.maps.uniques.readerSawUniqueButWasnT', { name: run.name }) }}
        </p>
        <div v-if="savedText" class="flex items-center justify-between gap-2">
          <p class="text-[12px] text-emerald-300" role="status">{{ savedText }}</p>
          <button
            v-if="undo"
            type="button"
            class="h-7 px-3 rounded-md font-medium text-gold hover:bg-gold/15 focus-visible:ring-2 focus-visible:ring-gold/60 shrink-0"
            @click="emit('undo', undo)"
          >
            {{ t('dashboard.maps.uniques.undo') }}
          </button>
        </div>
        <p :class="!pieces.length && !saving ? 'text-[12px] text-slate-300' : 'sr-only'" role="status">
          <template v-if="!pieces.length && !saving">{{ t('dashboard.maps.uniques.mapMoreUniquesConfirm') }}</template>
        </p>

        <fieldset v-if="pieces.length > 1" class="flex flex-col gap-1">
          <legend class="label mb-1">{{ t('dashboard.maps.uniques.item') }}</legend>
          <div class="flex flex-wrap gap-1">
            <button
              v-for="(item, position) in pieces"
              :key="item.id ?? `no-row-${position}`"
              type="button"
              :aria-pressed="position === index"
              :class="[
                'h-7 px-2 rounded-md text-[12px] ring-1 transition-colors',
                position === index ? 'bg-gold/[0.12] ring-gold/50 text-slate-100' : 'bg-white/[0.03] ring-white/[0.06] text-slate-300 hover:bg-white/[0.06]',
              ]"
              @click="index = position"
            >
              {{ t('dashboard.maps.uniques.of', { value1: position + 1, length: pieces.length })
              }}<span v-if="where(item)" class="text-slate-400"> · {{ where(item) }}</span>
            </button>
          </div>
        </fieldset>
        <p v-else-if="where(piece)" class="text-[12px] text-slate-300">{{ t('dashboard.maps.uniques.inventory', { value1: where(piece) }) }}</p>

        <template v-if="uniques.length && pieces.length">
          <fieldset v-if="suggestions.length" class="flex flex-col gap-1">
            <legend class="label mb-1">
              {{ t('dashboard.maps.uniques.similarWhatReaderSaw') }}
              <span class="normal-case font-normal text-slate-400">{{ t('dashboard.maps.uniques.checkGame') }}</span>
            </legend>
            <label
              v-for="(item, position) in suggestions"
              :key="item.id"
              :class="[
                'flex items-center gap-3 px-3 py-2 rounded-lg ring-1 cursor-pointer transition-colors has-[input:focus-visible]:ring-2 has-[input:focus-visible]:ring-gold',
                picked === item.id ? 'bg-gold/[0.08] ring-gold/50' : 'bg-white/[0.03] ring-white/[0.06] hover:bg-white/[0.06]',
              ]"
            >
              <input
                v-model="picked"
                type="radio"
                name="unique"
                :value="item.id"
                class="accent-gold w-4 h-4 shrink-0"
                :data-autofocus="position === 0 || null"
                @keydown.enter="onSuggestionEnter($event, item)"
              />
              <img v-if="item.icon" :src="item.icon" alt="" class="w-7 h-7 object-contain shrink-0" />
              <span class="min-w-0 flex-1 text-slate-100 truncate">{{ item.name }}</span>
              <span v-if="item.value_divine == null" class="text-[11px] italic text-slate-300 shrink-0">{{ t('dashboard.maps.uniques.price') }}</span>
              <span v-else class="font-mono text-[12px] text-slate-300 shrink-0">{{
                t('dashboard.maps.uniques.div', { value1: div(item.value_divine) })
              }}</span>
            </label>
          </fieldset>

          <div class="flex flex-col gap-1">
            <label class="label" :for="searchId">{{ t('dashboard.maps.uniques.searchCatalog') }}</label>
            <ItemPicker
              v-model="searched"
              @typing="picked = ''"
              inline
              optional
              submit-on-enter
              :autofocus="!suggestions.length"
              :catalog="uniques"
              :input-id="searchId"
              :placeholder="t('dashboard.maps.uniques.uniqueNameHeadhunterAstramentis')"
              :empty-text="t('dashboard.maps.uniques.noMatches')"
            />
            <p class="text-[11px] text-slate-300">{{ t('dashboard.maps.uniques.tFindIsnTCatalogLeave') }}</p>
          </div>
        </template>
        <p v-else-if="pieces.length" :class="['text-[12px]', timedOut ? 'text-amber-200' : 'text-slate-300']" role="status">
          {{ waitText(timedOut ? t('dashboard.maps.uniques.uniqueItemCatalogDidnTLoad') : t('dashboard.maps.uniques.loadingUniqueItemCatalog')) }}
        </p>

        <p v-if="error" class="text-[12px] text-rose-300" role="alert">{{ error }}</p>
      </div>

      <footer class="flex items-center justify-end gap-2 px-5 py-3 border-t border-white/[0.06] shrink-0">
        <button
          type="button"
          class="h-8 px-3 rounded-md text-[13px] text-slate-200 bg-white/[0.06] ring-1 ring-white/10 hover:bg-white/10"
          @click="emit('close')"
        >
          {{ t('dashboard.backupsSection.cancel') }}
        </button>
        <button
          type="submit"
          :disabled="!chosenItem || !!saving || !pieces.length"
          class="h-8 px-3 rounded-md text-[13px] font-medium bg-gold/90 text-ink hover:bg-gold disabled:opacity-50"
        >
          {{
            saving
              ? t('dashboard.maps.uniques.saving')
              : !pieces.length
                ? t('dashboard.maps.uniques.noChoices')
                : chosenItem
                  ? t('dashboard.maps.uniques.useItem', { name: chosenItem.name })
                  : t('dashboard.maps.uniques.chooseUnique')
          }}
        </button>
      </footer>
    </form>
  </div>
</template>
