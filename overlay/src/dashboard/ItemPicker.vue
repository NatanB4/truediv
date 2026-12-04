<script setup>
import { categoryLabel, itemLabel } from '../itemLabels.js';
import { t } from '../i18n/index.js';

import { computed, inject, nextTick, ref, watch } from 'vue';
import { div } from '../format.js';
import { ENGINE_WAIT } from '../engineTexts.js';

const waitText = inject(ENGINE_WAIT, (loading) => loading);
// Busca de item do catálogo: filtra enquanto digita, setas + Enter para
// escolher, Esc fecha. O estado é local, então a atualização da dashboard
// a cada segundo não fecha a lista.
const props = defineProps({
  modelValue: { type: String, default: '' },
  catalog: { type: Array, default: () => [] },
  // id do campo, para um <label for> de fora.
  inputId: { type: String, default: undefined },
  placeholder: { type: String, default: '' },
  // Lista no fluxo da página (dentro de diálogo com rolagem), em vez de flutuar sobre o que vem abaixo.
  inline: Boolean,
  // Há outra forma de escolher (ex.: sugestões ao lado): campo vazio não acende o anel âmbar.
  optional: Boolean,
  // Foco inicial do diálogo em volta (`useDialog` procura o [data-autofocus]).
  autofocus: Boolean,
  // Enter com a lista fechada envia o formulário em volta (em vez de não fazer nada).
  submitOnEnter: Boolean,
  // Texto da busca sem resultado (o padrão fala de "item").
  emptyText: String,
});
const emit = defineEmits(['update:modelValue', 'typing']);

const LIMIT = 40;
const query = ref('');
const open = ref(false);
const active = ref(0);
const list = ref(null);

const selected = computed(() => props.catalog.find((item) => item.id === props.modelValue) || null);
watch(
  selected,
  (item) => {
    if (item && !open.value) query.value = itemLabel(item);
  },
  { immediate: true },
);
// Escolha limpa por fora (ex.: outra opção marcada ao lado) com a lista fechada: o campo esvazia junto.
watch(
  () => props.modelValue,
  (value) => {
    if (!value && !open.value) query.value = '';
  },
);

const normalize = (text) => text.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');
const results = computed(() => {
  const terms = normalize(query.value).split(/\s+/).filter(Boolean);
  if (!terms.length) return props.catalog.slice(0, LIMIT);
  const scored = [];
  for (const item of props.catalog) {
    const name = normalize(itemLabel(item));
    if (!terms.every((term) => name.includes(term))) continue;
    // Começa com o texto > palavra que começa com o texto > contém.
    const first = terms[0];
    const score = name.startsWith(first) ? 0 : name.split(/\s+/).some((word) => word.startsWith(first)) ? 1 : 2;
    scored.push([score, item]);
  }
  return scored
    .sort((a, b) => a[0] - b[0] || a[1].name.localeCompare(b[1].name))
    .slice(0, LIMIT)
    .map(([, item]) => item);
});
watch(results, () => (active.value = 0));
// No fluxo (diálogo com rolagem), a lista que abre embaixo do campo entra na área visível.
watch(open, async (value) => {
  if (!value || !props.inline) return;
  await nextTick();
  list.value?.scrollIntoView({ block: 'nearest' });
});
// Um estado por vez: carregando, campo vazio ou busca sem resultado.
const emptyMessage = computed(() => {
  if (!props.catalog.length) return waitText(t('dashboard.itemPicker.loadingCatalog'));
  if (!query.value.trim()) return t('dashboard.itemPicker.enterItemName');
  return props.emptyText ?? t('dashboard.itemPicker.noMatches');
});

function choose(item) {
  emit('update:modelValue', item.id);
  query.value = itemLabel(item);
  open.value = false;
}
function onInput() {
  open.value = true;
  emit('typing', query.value);
  if (selected.value && query.value !== itemLabel(selected.value)) emit('update:modelValue', '');
}
async function move(step) {
  if (!open.value) open.value = true;
  if (!results.value.length) return;
  active.value = (active.value + step + results.value.length) % results.value.length;
  await nextTick();
  list.value?.children[active.value]?.scrollIntoView({ block: 'nearest' });
}
function onEnter(event) {
  if (open.value && results.value[active.value]) {
    event.preventDefault();
    choose(results.value[active.value]);
  } else if (open.value || !props.submitOnEnter) event.preventDefault();
}
// Esc com a lista aberta fecha só a lista (o diálogo em volta continua aberto).
function onEsc(event) {
  if (!open.value) return;
  event.preventDefault();
  event.stopPropagation();
  open.value = false;
}
function onBlur() {
  open.value = false;
  if (selected.value) query.value = itemLabel(selected.value);
}
</script>

<template>
  <div class="relative">
    <div class="relative">
      <img v-if="selected?.icon" :src="selected.icon" alt="" class="absolute left-2 top-1/2 -translate-y-1/2 w-5 h-5 object-contain pointer-events-none" />
      <input
        :id="inputId"
        v-model="query"
        :class="[
          'w-full h-8 rounded-md bg-black/30 ring-1 px-2 text-[12px] text-slate-100 focus:outline-none',
          selected ? 'pl-8 ring-white/10 focus:ring-gold/60' : optional ? 'ring-white/10 focus:ring-gold/60' : 'ring-amber-400/50 focus:ring-amber-300/70',
        ]"
        :placeholder="placeholder || t('dashboard.itemPicker.searchExaltedCrisisFragment')"
        :data-autofocus="autofocus || null"
        autocomplete="off"
        spellcheck="false"
        role="combobox"
        :aria-expanded="open"
        @focus="open = true"
        @input="onInput"
        @keydown.down.prevent="move(1)"
        @keydown.up.prevent="move(-1)"
        @keydown.enter="onEnter"
        @keydown.esc="onEsc"
        @blur="onBlur"
      />
    </div>
    <ul
      v-if="open"
      ref="list"
      role="listbox"
      :class="[
        'mt-1 max-h-64 overflow-y-auto rounded-lg bg-[#111722] ring-1 ring-white/15 py-1',
        inline ? 'relative' : 'absolute z-30 left-0 right-0 shadow-2xl',
      ]"
    >
      <li
        v-for="(item, index) in results"
        :key="item.id"
        role="option"
        :aria-selected="index === active"
        :class="['flex items-center gap-2 pl-2 pr-3 py-2 cursor-pointer', index === active ? 'bg-white/10' : 'hover:bg-white/[0.05]']"
        @mousedown.prevent="choose(item)"
        @mousemove="active = index"
      >
        <!-- Caixa do ícone sempre reservada (alinha a lista); sem ícone em cache, a inicial da categoria. -->
        <img v-if="item.icon" :src="item.icon" alt="" class="w-6 h-6 object-contain shrink-0" />
        <span v-else class="w-6 h-6 shrink-0 rounded bg-white/5 flex items-center justify-center text-[11px] font-semibold text-slate-400" aria-hidden="true">{{
          (categoryLabel(item.category) || '?').charAt(0)
        }}</span>
        <span class="flex-1 min-w-0 text-[12px] text-slate-100 truncate">{{ itemLabel(item) }}</span>
        <span class="text-[11px] text-slate-300 shrink-0">{{ categoryLabel(item.category) }}</span>
        <span v-if="item.value_divine == null" class="w-20 text-right text-[11px] italic text-slate-300 shrink-0">{{ t('dashboard.itemPicker.price') }}</span>
        <span v-else class="w-20 text-right font-mono text-[11px] text-slate-300 shrink-0">{{ div(item.value_divine) }}</span>
      </li>
      <li v-if="!results.length" class="px-3 py-2 text-[12px] text-slate-300" role="status">{{ emptyMessage }}</li>
    </ul>
  </div>
</template>
