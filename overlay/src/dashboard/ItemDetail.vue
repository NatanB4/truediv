<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { UserGroupIcon } from '@heroicons/vue/16/solid';
import { div } from '../format.js';
import { RANGE_SOURCE_TEXT, hasRange, votesText } from '../prices.js';
import { isUnpriced, partlyUnpriced, quoteLines } from '../quotes.js';
import Drawer from './Drawer.vue';
import { pill } from './ui.js';

const props = defineProps({
  item: { type: Object, required: true },
  result: { type: Object, default: null },
  pushed: Boolean,
});
const emit = defineEmits(['close', 'suggest']);

const MAX_PRICE = 100_000; // mesmo teto do motor e do servidor
const DECIMAL = /^\d+([.,]\d+)?$/;

// Preço digitado e não enviado fica guardado por item enquanto a janela estiver aberta:
// fechar o painel (clique fora, Esc) não perde o voto em silêncio.
const DRAFTS = 'truediv.priceDrafts';
const drafts = () => {
  try {
    return JSON.parse(sessionStorage.getItem(DRAFTS) || '{}');
  } catch {
    return {};
  }
};
function saveDraft(id, value) {
  const all = drafts();
  if (String(value).trim()) all[id] = value;
  else delete all[id];
  sessionStorage.setItem(DRAFTS, JSON.stringify(all));
}
const price = ref(drafts()[props.item.id] || '');
watch(price, (value) => saveDraft(props.item.id, value));
const kind = ref('estimate');
const sending = ref(false);
const invalid = ref('');
// M5 (QA de abuso da interface): sem resposta do motor (parado, reiniciando), o envio não fica preso em "Enviando…".
const SEND_TIMEOUT_MS = 10000;
const timedOut = ref('');
let sendTimer = null;
function stopSending() {
  clearTimeout(sendTimer);
  sending.value = false;
}
onBeforeUnmount(() => clearTimeout(sendTimer));
const input = ref(null);

const feedback = computed(() => (props.result?.item_id === props.item.id ? props.result : null));
watch(feedback, (value) => {
  if (!value) return;
  stopSending();
  timedOut.value = ''; // a resposta chegou: o aviso de prazo não fica junto dela
  if (value.ok) price.value = '';
});
// Trocar de item traz o rascunho dele (ou nada) e volta ao campo de preço.
watch(
  () => props.item.id,
  (id) => {
    price.value = drafts()[id] || '';
    invalid.value = '';
    timedOut.value = '';
    stopSending();
    input.value?.focus({ preventScroll: true });
  },
);

// O valor do loot é o gravado na hora da leitura (W7): preço, fonte, data da cotação e taxa Ex/Div de
// cada lote. As cotações de agora aparecem à parte, só para comparar e sugerir preço.
const unpriced = computed(() => isUnpriced(props.item));
// Único a confirmar (o leitor não teve certeza do nome): sem preço até o jogador escolher o nome no mapa.
const unidentified = computed(() => props.item.id === 'unique_unidentified');
const partial = computed(() => partlyUnpriced(props.item));
const MAX_LINES = 6; // a soma de um período pode ter muitas cotações: mostra as primeiras e diz quantas faltam
const lines = computed(() => quoteLines(props.item, div));
const rangePos = computed(() => {
  const { low, mid, high } = props.item;
  const span = high - low;
  return span > 0 ? `${(((mid - low) / span) * 100).toFixed(1)}%` : '50%';
});

function submit() {
  if (sending.value) return;
  const text = String(price.value).trim();
  const value = DECIMAL.test(text) ? Number(text.replace(',', '.')) : NaN;
  if (!Number.isFinite(value) || value <= 0 || value > MAX_PRICE) {
    invalid.value = `Informe um preço em divine maior que zero e até ${MAX_PRICE.toLocaleString('pt-BR')}.`;
    return;
  }
  invalid.value = '';
  timedOut.value = '';
  sending.value = true;
  sendTimer = setTimeout(() => {
    sending.value = false;
    timedOut.value = 'O motor não respondeu. Confira o aviso no topo da dashboard e tente de novo.';
  }, SEND_TIMEOUT_MS);
  emit('suggest', { item_id: props.item.id, price: value, kind: kind.value });
}
</script>

<template>
  <Drawer :title="item.name" :pushed="pushed" @close="emit('close')">
    <template #lead>
      <div class="w-7 h-7 rounded-md bg-black/30 ring-1 ring-white/10 flex items-center justify-center shrink-0">
        <img v-if="item.icon" :src="item.icon" alt="" class="w-5 h-5 object-contain" />
      </div>
    </template>

    <section class="flex flex-col gap-1">
      <div class="flex items-baseline gap-2">
        <span v-if="unidentified" class="num-display text-[20px] leading-7 text-amber-200">sem nome</span>
        <span v-else-if="unpriced" class="num-display text-[20px] leading-7 text-amber-200">sem cotação</span>
        <template v-else>
          <span class="num-display text-[24px] leading-7 text-slate-100">{{ div(item.unit) }}</span>
          <span class="text-[12px] text-slate-300">div/un</span>
        </template>
      </div>
      <span v-if="unidentified" class="text-[12px] text-amber-200">
        Abra o mapa na aba Mapas e clique em "Escolher" no card dele: o valor do único entra no lucro.
      </span>
      <span v-else-if="unpriced" class="text-[12px] text-slate-300"> {{ item.quantity }} no loot, fora da soma: sem cotação não é o mesmo que valer 0. </span>
      <span v-else class="text-[12px] text-slate-300">
        {{ item.quantity }} no loot = {{ div(item.total) }} div<template v-if="partial"> · {{ partial }} (fora da soma)</template>
      </span>
      <div v-if="hasRange(item)" class="mt-2 flex flex-col gap-1">
        <div class="relative h-2 rounded-full bg-white/[0.06]">
          <span class="absolute inset-y-0 left-0 right-0 rounded-full bg-sky-400/40"></span>
          <span class="absolute -top-1 w-0.5 h-4 -ml-px rounded-full bg-slate-100" :style="{ left: rangePos }"></span>
        </div>
        <div class="flex justify-between font-mono text-[11px] text-slate-300 tabular-nums">
          <span>baixa {{ div(item.low) }}</span
          ><span class="text-slate-200">média {{ div(item.mid) }}</span
          ><span>alta {{ div(item.high) }}</span>
        </div>
        <span v-if="RANGE_SOURCE_TEXT[item.range_source]" class="text-[11px] text-slate-300">{{ RANGE_SOURCE_TEXT[item.range_source] }}</span>
      </div>
    </section>

    <section class="flex flex-col gap-2" data-record>
      <span class="label">Valor gravado no loot</span>
      <template v-if="lines.length">
        <ul class="flex flex-col gap-2">
          <li v-for="(line, index) in lines.slice(0, MAX_LINES)" :key="index" class="flex flex-col">
            <span class="flex items-baseline justify-between gap-3 font-mono tabular-nums text-[12px]">
              <span class="text-slate-300">{{ line.quantity }} ×</span>
              <span :class="line.priced ? 'text-slate-100' : 'text-amber-200'">{{ line.value }}</span>
            </span>
            <span class="text-[11px] text-slate-300">{{ line.detail }}</span>
          </li>
        </ul>
        <span v-if="lines.length > MAX_LINES" class="text-[11px] text-slate-300">e mais {{ lines.length - MAX_LINES }} cotações de outros mapas.</span>
        <span class="text-[11px] text-slate-300">{{
          unpriced
            ? 'Não havia cotação quando o inventário foi lido. Uma cotação que apareça depois não muda este loot.'
            : 'É o que valia quando o inventário foi lido. Não muda com as cotações de hoje.'
        }}</span>
      </template>
      <span v-else class="text-[12px] text-slate-300">
        Procedência não registrada: este loot é de antes de o TrueDiv gravar a fonte e a data da cotação com o mapa. O valor é o da época.
      </span>
    </section>

    <section v-if="!unidentified" class="flex flex-col gap-2">
      <span class="label">Cotações de agora (div por unidade)</span>
      <span class="-mt-1 mb-1 text-[12px] text-slate-300">Para comparar e sugerir preço. Não mudam o valor gravado.</span>
      <div class="flex items-baseline justify-between gap-3">
        <span class="text-slate-200">poe.ninja</span>
        <span class="font-mono tabular-nums text-slate-100">{{ item.ninja_divine != null ? div(item.ninja_divine) : 'sem cotação' }}</span>
      </div>
      <div class="flex items-baseline justify-between gap-3">
        <span class="flex items-center gap-1 text-slate-200">
          <UserGroupIcon class="w-3 h-3 text-sky-300/80" />Comunitário
          <span class="ml-2 text-[11px] text-slate-300">{{ votesText(item.votes) }}</span>
        </span>
        <span class="font-mono tabular-nums text-slate-100">{{ item.community_divine != null ? div(item.community_divine) : '—' }}</span>
      </div>
    </section>

    <form v-if="!unidentified" class="flex flex-col gap-3" @submit.prevent="submit">
      <span class="label">Sugerir preço</span>
      <div class="flex gap-2">
        <button type="button" :class="pill(kind === 'estimate')" :aria-pressed="kind === 'estimate'" @click="kind = 'estimate'">Acho que vale</button>
        <button type="button" :class="pill(kind === 'sold')" :aria-pressed="kind === 'sold'" @click="kind = 'sold'">Vendi por</button>
      </div>
      <div class="flex items-center gap-2">
        <input
          ref="input"
          data-autofocus
          v-model="price"
          type="text"
          inputmode="decimal"
          placeholder="ex.: 0.15"
          aria-label="Preço em divine por unidade"
          class="w-28 h-8 px-3 rounded-md bg-black/40 ring-1 ring-white/10 focus:ring-gold/50 outline-none font-mono text-[13px]"
        />
        <span class="text-slate-300">div por unidade</span>
      </div>
      <button
        type="submit"
        :disabled="sending"
        class="self-start h-8 px-4 rounded-md bg-gold/20 text-gold hover:bg-gold/30 disabled:opacity-50 text-[13px] font-medium"
      >
        {{ sending ? 'Enviando…' : 'Enviar' }}
      </button>
      <span v-if="invalid" class="text-[12px] text-rose-300">{{ invalid }}</span>
      <span v-else-if="timedOut" class="text-[12px] text-amber-300">{{ timedOut }}</span>
      <span v-else-if="feedback" :class="['text-[12px]', feedback.ok ? 'text-emerald-300' : 'text-amber-300']">
        {{ feedback.message }}
        <span v-if="feedback.ok" class="block mt-1 text-[11px] text-slate-300">
          O comunitário usa a mediana de pelo menos 5 votos e entra na próxima atualização das cotações.
        </span>
      </span>
      <span class="text-[12px] text-slate-300"
        >Vai o preço, o item, a liga e um código aleatório desta instalação. O servidor guarda por 14 dias uma marca embaralhada da sua rede (não o IP) para
        contar uma voz por rede.</span
      >
    </form>
  </Drawer>
</template>
