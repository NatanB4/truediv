<script setup>
import { computed, inject, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { CheckIcon, NoSymbolIcon } from '@heroicons/vue/16/solid';
import { div } from '../format.js';
import { CELL_REPLY, createCellReview, waystoneLevels } from './cellReview.js';
import { createClickGuard } from './clickGuard.js';
import ItemPicker from './ItemPicker.vue';

// Itens não lidos de um mapa: o recorte de cada célula e a correção por clique.
// "Isto é…" escolhe no catálogo (entra no loot deste mapa); "Não conta" descarta o aviso.
const props = defineProps({
  cells: { type: Array, default: () => [] },
  catalog: { type: Array, default: () => [] },
  maxQuantity: { type: Number, default: null },
});
const emit = defineEmits(['command', 'refresh', 'need-catalog']);
const reply = inject(CELL_REPLY, ref(null));

const open = ref(null); // id da célula em edição
const itemId = ref('');
const stackQuantity = ref(1);
const editor = ref(null);
const trigger = ref(null);
const waiting = ref(false);
const error = ref('');
const guard = createClickGuard();
const review = createCellReview({
  send: (...args) => emit('command', ...args),
  onTimeout: () => {
    waiting.value = false;
    error.value = 'O TrueDiv não respondeu. Confira o estado da célula e tente de novo.';
    emit('refresh');
  },
});
onBeforeUnmount(review.close);
watch(reply, (message) => {
  if (!review.answer(message)) return;
  waiting.value = false;
  if (message.type === 'error') error.value = message.message || 'Não foi possível salvar a conferência.';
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
const NOT_STACKABLE = 'Este item não empilha';
const suggestedQuantity = (cell) => (cell.quantity === null ? '' : cell.quantity || 1);
const quantity = computed({
  get: () => (single.value ? 1 : stackQuantity.value),
  set: (value) => (stackQuantity.value = value),
});
const needsQuantity = computed(() => current.value?.quantity === null && !single.value);
const consumptionSide = computed(() => current.value?.consumption_side);
const beforeQuantity = computed(() => (current.value?.item_id === itemId.value ? current.value.before_quantity : null));
const singleWithStack = computed(() => single.value && current.value?.quantity > 1);
const validQuantity = computed(() => Number.isInteger(quantity.value) && quantity.value >= 1 && quantity.value <= props.maxQuantity);
const valid = computed(() => {
  if (current.value?.waystone) return !!levelChosen.value;
  if (consumptionSide.value && (current.value.consumption_legacy || itemId.value !== current.value.item_id)) return false;
  return !!chosen.value && validQuantity.value;
});
const consumptionTotal = computed(() => current.value.consumption_read_quantity + current.value.consumption_labeled_quantity + quantity.value);
const quantityError = computed(() => {
  if (!chosen.value || validQuantity.value) return '';
  if (props.maxQuantity == null) return 'Aguardando o limite de quantidade do motor…';
  if (needsQuantity.value && quantity.value === '') return '';
  return `A quantidade precisa ser um número inteiro entre 1 e ${props.maxQuantity}.`;
});

async function edit(cell, event) {
  if (waiting.value || guard.blocked()) return;
  if (open.value === cell.id) {
    open.value = null;
    return;
  }
  open.value = cell.id;
  trigger.value = event.currentTarget;
  error.value = '';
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
  error.value = '';
  waiting.value = review.submit(command, { id: current.value.id, ...payload });
}

function confirm() {
  if (!valid.value) return;
  submit('cell_label', { item_id: itemId.value, quantity: quantity.value });
}
function dismiss() {
  if (waiting.value || guard.blocked()) return;
  const ok = window.confirm('Marcar que esta célula não conta para o lucro? Você pode desfazer na conferência.');
  guard.hold();
  if (ok) submit('cell_dismiss', { confirm: true });
}
function restore() {
  submit('cell_restore');
}
// A célula some ou muda de estado (rótulo salvo): o editor fecha.
watch(
  () => current.value?.status,
  (status, before) => {
    if (!waiting.value && before && status !== before) open.value = null;
  },
);

const label = (cell) => {
  const name = cell.name ?? (cell.waystone ? 'Waystone' : cell.quantity === null ? 'Quantidade a confirmar' : 'Item não lido');
  const base = `${name}, ${cell.quantity > 1 ? `pilha de ${cell.quantity}, ` : ''}entrada ${cell.entry}`;
  if (cell.status === 'labeled') return `${base}: rotulado como ${cell.label.name} ×${cell.label.quantity}`;
  if (cell.status === 'dismissed') return `${base}: marcado como não conta`;
  if (cell.waystone) return `${base}. Cotação ?. Clique para confirmar o nível.`;
  if (cell.consumption_side) return `${base}. Consumo: confirme o total ${consumptionMoment(cell.consumption_side)}.`;
  return cell.item_id ? `${base}. Clique para confirmar a quantidade.` : `${base}: clique para dizer qual item é`;
};
const consumptionMoment = (side) => (side === 'previous' ? 'na leitura anterior' : 'ao entrar no mapa');
const price = (unit) => (unit == null ? '?' : `${div(unit)} Div`);
const tile =
  'relative w-12 h-12 rounded-md ring-1 overflow-hidden transition-[box-shadow,opacity] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold/70';
const button = 'h-8 px-3 rounded-md text-[12px] font-medium transition-colors disabled:opacity-40 disabled:cursor-not-allowed';
</script>

<template>
  <div class="flex flex-col gap-2" @keydown.esc="escape">
    <div class="flex items-baseline justify-between gap-2">
      <h3 class="text-[12px] font-semibold text-slate-200">Rotular itens</h3>
      <span class="text-[11px] text-slate-300">{{ pending ? `${pending} para conferir` : 'Tudo conferido' }}</span>
    </div>
    <ul class="flex flex-wrap gap-2" aria-label="Recortes das células não lidas">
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
            <span class="font-mono text-[12px] text-amber-200" aria-label="Cotação pendente">{{ price(current.unit) }}</span>
          </div>
          <label class="text-[11px] text-slate-300" :for="`level-${current.id}`">Nível da Waystone</label>
          <select
            :id="`level-${current.id}`"
            v-model="itemId"
            :disabled="waiting || !levels.length"
            class="h-8 rounded-md bg-slate-900 ring-1 ring-white/10 px-2 text-[12px] text-slate-100 focus:outline-none focus:ring-gold/60 disabled:opacity-60"
          >
            <option value="" disabled>{{ levels.length ? 'Escolher nível' : catalog.length ? 'Sem níveis no catálogo' : 'Aguardando catálogo…' }}</option>
            <option v-for="item in levels" :key="item.id" :value="item.id">Nível {{ item.level }}</option>
          </select>
        </div>
        <fieldset v-else :disabled="waiting" class="flex items-center gap-2">
          <img v-if="current.image" :src="current.image" alt="Recorte da célula" class="w-10 h-10 rounded object-cover ring-1 ring-white/10 shrink-0" />
          <div class="flex-1 min-w-0">
            <label class="block mb-1 text-[11px] text-slate-300" :for="`item-${current.id}`">Isto é…</label>
            <ItemPicker v-model="itemId" :catalog="catalog" :input-id="`item-${current.id}`" />
          </div>
          <div class="w-20 shrink-0">
            <label class="block mb-1 text-[11px] text-slate-300" :for="`qty-${current.id}`">Quantidade</label>
            <input
              :id="`qty-${current.id}`"
              v-model.number="quantity"
              type="number"
              min="1"
              :max="maxQuantity"
              step="1"
              :disabled="single"
              :title="single ? NOT_STACKABLE : undefined"
              class="w-full h-8 rounded-md bg-black/30 ring-1 ring-white/10 px-2 font-mono text-[12px] text-slate-100 focus:outline-none focus:ring-gold/60 disabled:opacity-60 disabled:cursor-not-allowed"
              @keydown.enter.prevent="confirm"
            />
          </div>
        </fieldset>
        <p :class="quantityError || needsQuantity || singleWithStack ? 'text-[12px] leading-snug text-amber-300' : 'sr-only'" role="status">
          <template v-if="quantityError">{{ quantityError }}</template>
          <template v-else-if="current.consumption_legacy">A leitura antiga não tem o subtotal necessário para recalcular o consumo.</template>
          <template v-else-if="consumptionSide">
            {{ current.name }}. Informe a quantidade da pilha do recorte {{ consumptionMoment(consumptionSide) }}. Já lido nesta leitura:
            {{ current.consumption_read_quantity }}.
            <template v-if="current.consumption_labeled_quantity"> Já confirmado: {{ current.consumption_labeled_quantity }}. </template>
            <template v-if="validQuantity"> Total com esta pilha: {{ consumptionTotal }}. </template>
            <template v-if="current.consumption_peer_quantity != null"> Na outra leitura: {{ current.consumption_peer_quantity }}. </template>
          </template>
          <template v-else-if="needsQuantity">
            {{
              current.name ? `Item: ${chosen?.name ?? current.name}${beforeQuantity == null ? '' : ` (antes: ${beforeQuantity})`}.` : 'Quantidade a confirmar.'
            }}
            Informe quantas unidades devem entrar no loot.
          </template>
          <span v-if="singleWithStack" class="block">O recorte mostra pilha {{ current.quantity }}; confira se o item está certo.</span>
        </p>
        <div class="flex items-center justify-end gap-2">
          <button :class="[button, 'text-slate-300 hover:bg-white/[0.06]']" :disabled="waiting || !!consumptionSide" @click="dismiss">Não conta</button>
          <button :class="[button, 'bg-gold/90 text-ink hover:bg-gold']" :disabled="waiting || !valid" @click="confirm">
            {{ waiting ? 'Salvando…' : current.waystone ? 'Confirmar nível' : consumptionSide ? 'Confirmar quantidade' : 'Entrar no loot' }}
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
          <span v-else class="text-slate-300">Marcado como "não conta".</span>
        </span>
        <button
          :class="[button, 'text-slate-300 hover:bg-white/[0.06]']"
          :disabled="waiting || current.consumption_legacy"
          :title="current.consumption_legacy ? 'A leitura antiga não tem o subtotal necessário para recalcular o consumo.' : undefined"
          @click="restore"
        >
          Desfazer
        </button>
      </div>
      <p v-if="error" class="text-[11px] text-amber-200" role="alert">{{ error }}</p>
    </div>
  </div>
</template>
