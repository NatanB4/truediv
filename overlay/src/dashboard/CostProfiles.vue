<script setup>
import { computed, nextTick, ref, watch } from 'vue';
import { CheckCircleIcon, PencilSquareIcon, PlusIcon, TrashIcon, XMarkIcon } from '@heroicons/vue/24/outline';
import { div } from '../format.js';
import { cacheCatalog as onlyCache, componentPrice, componentUnpriced, costUnpricedText, tabletKey, usesLeft } from '../costs.js';
import { COST_LIMITS, componentNeedsFix, lineTotal } from '../costs.js';
import ItemPicker from './ItemPicker.vue';
import { useDialog, useBackdrop } from './dialog.js';

// Perfis de custo: o ativo vale para cada mapa novo (preço congelado na entrada).
const props = defineProps({
  profiles: { type: Array, default: () => [] },
  active: { type: Number, default: null },
  catalog: { type: Array, default: () => [] },
  // Catálogo ampliado (scope "label"): só tablets e waystones viram cotação do cache.
  cacheCatalog: { type: Array, default: () => [] },
  exaltedPerDivine: { type: Number, default: 1 },
  // Estratégia com a exclusão a caminho (id) ou false.
  deleting: { type: [Number, Boolean], default: false },
});
const emit = defineEmits(['close', 'save', 'delete', 'activate', 'tablet-new']);
const backdrop = useBackdrop(() => emit('close'));

const KINDS = [
  ['catalog', 'Item do catálogo'],
  ['manual', 'Preço manual'],
  ['tablet', 'Tablet (÷ usos)'],
];
const draft = ref(null);
// Esc fecha, Tab preso e foco de volta à origem, como nos outros diálogos.
const panel = ref(null);
useDialog(panel, { close: () => emit('close') });
const byId = computed(() => new Map(props.catalog.map((item) => [item.id, item])));
const quotes = computed(() => onlyCache(props.cacheCatalog));
const quoteById = computed(() => new Map(quotes.value.map((item) => [item.id, item])));
// Tablets de cada perfil com os usos que o tablet atual ainda tem (motor: uses_spent).
const tablets = (profile) => profile.components.filter((c) => c.kind === 'tablet');

function blank(kind = 'manual') {
  if (kind === 'catalog') return { kind, item_id: '', quantity: 1 };
  return { kind, label: kind === 'tablet' ? 'Tablet' : 'Waystone', price: 0, unit: 'ex', quantity: 1, uses: 10 };
}
function edit(profile) {
  draft.value = profile
    ? { id: profile.id, name: profile.name, components: profile.components.map((c) => ({ ...c })) }
    : { id: null, name: '', components: [blank('manual')] };
}
// A estratégia excluída some com o botão que tinha o foco: ele vai para a lixeira da linha seguinte (ou da anterior), ou para
// "Nova estratégia" quando era a última.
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
  draft.value.components[index] = blank(kind);
}
// Custo da linha no rascunho; null quando a conta estoura (o motor recusaria o valor).
function lineCost(component) {
  if (component.kind === 'catalog') return lineTotal(byId.value.get(component.item_id)?.value_divine || 0, Number(component.quantity) || 0);
  const { perUse } = componentPrice(component, quoteById.value, props.exaltedPerDivine);
  return lineTotal(perUse, Number(component.quantity) || 0);
}
// Item de catálogo só vale se escolhido da lista; sem isso o motor recusaria.
const missingItem = computed(() => draft.value?.components.some((c) => c.kind === 'catalog' && !c.item_id));
const canSave = computed(() => draft.value && draft.value.name.trim() && !missingItem.value);
const draftTotal = computed(() => (draft.value ? draft.value.components.reduce((sum, c) => sum + (lineCost(c) ?? 0), 0) : 0));
// Sem cotação agora (item do catálogo, ou preço em exalted sem a taxa Ex/Div): fora do custo, não custa 0.
const lineUnpriced = (component) => componentUnpriced(component, byId.value, quoteById.value, props.exaltedPerDivine);
const draftUnpriced = computed(() => (draft.value ? draft.value.components.filter(lineUnpriced).length : 0));
function save() {
  if (!canSave.value) return;
  const components = draft.value.components.map((component) => ({ ...component }));
  emit('save', { id: draft.value.id, profile: { name: draft.value.name, components } });
  draft.value = null;
}
const input = 'h-8 rounded-md bg-black/30 ring-1 ring-white/10 px-2 text-[12px] text-slate-100 focus:outline-none focus:ring-gold/60';
</script>

<template>
  <div class="absolute inset-0 z-50 flex justify-end bg-black/50" @mousedown="backdrop.mousedown" @mouseup="backdrop.mouseup" @click="backdrop.click">
    <aside
      ref="panel"
      role="dialog"
      aria-modal="true"
      aria-label="Estratégias e custo de entrada"
      class="w-[560px] h-full flex flex-col bg-ink ring-1 ring-white/10 shadow-2xl"
    >
      <header class="flex items-center justify-between h-12 pl-4 pr-2 border-b border-white/[0.06]">
        <h2 class="text-[14px] font-semibold text-slate-100">Estratégias e custo de entrada</h2>
        <button class="w-8 h-8 rounded-md flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10" @click="emit('close')">
          <XMarkIcon class="w-4 h-4" />
        </button>
      </header>

      <div v-if="!draft" class="flex-1 overflow-y-auto p-4 flex flex-col gap-2">
        <p class="text-[12px] text-slate-300 mb-1">
          A estratégia ativa vira o custo de cada mapa novo, com o preço do momento. Para um mapa já feito, troque o custo na tabela.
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
            :title="profile.id === active ? 'Estratégia ativa (clique para desativar)' : 'Ativar'"
            @click="emit('activate', profile.id === active ? null : profile.id)"
          >
            <CheckCircleIcon class="w-5 h-5" />
          </button>
          <div class="flex-1 min-w-0">
            <div class="text-[13px] text-slate-100 truncate">{{ profile.name }}</div>
            <div class="text-[11px] text-slate-300 truncate">{{ profile.components.length }} componente(s)</div>
            <div v-if="profile.invalid || profile.components.some((c) => c.invalid)" class="text-[11px] text-amber-200">
              {{ profile.components.length ? 'Valor gravado fora do limite: edite para corrigir.' : 'Gravada ilegível: exclua ou recrie.' }}
            </div>
            <div v-for="tablet in tablets(profile)" :key="tabletKey(profile.id, tablet)" class="flex items-center gap-2 text-[11px] text-slate-300">
              <span class="truncate">{{ tablet.label }}: restam {{ usesLeft(tablet) }} de {{ tablet.uses }} usos</span>
              <button
                class="shrink-0 h-6 px-2 rounded ring-1 ring-white/10 hover:bg-white/[0.06]"
                title="Comecei um tablet novo: a contagem de usos recomeça"
                @click="emit('tablet-new', { id: profile.id, key: tabletKey(profile.id, tablet) })"
              >
                Tablet novo
              </button>
            </div>
          </div>
          <span class="font-mono text-[13px] text-rose-300" :title="costUnpricedText(profile.cost_unpriced)">
            {{ div(profile.cost) }} div<span v-if="profile.cost_unpriced" class="text-amber-200"> +?</span>
          </span>
          <button
            class="w-7 h-7 rounded-md flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10"
            title="Editar"
            @click="edit(profile)"
          >
            <PencilSquareIcon class="w-4 h-4" />
          </button>
          <button
            class="w-7 h-7 rounded-md flex items-center justify-center text-slate-400 hover:text-rose-300 hover:bg-rose-500/15 aria-disabled:opacity-50"
            :ref="(el) => (trashButtons[profile.id] = el)"
            :title="deleting === profile.id ? 'Removendo…' : 'Remover'"
            :aria-disabled="deleting !== false || undefined"
            @click="emit('delete', profile.id)"
          >
            <TrashIcon class="w-4 h-4" />
          </button>
        </div>
        <div v-if="!profiles.length" class="py-8 text-center text-[12px] text-slate-300">Nenhuma estratégia ainda.</div>
        <button
          ref="newButton"
          class="mt-2 h-9 rounded-lg ring-1 ring-dashed ring-white/15 text-[13px] text-slate-300 hover:bg-white/[0.04] flex items-center justify-center gap-2"
          @click="edit(null)"
        >
          <PlusIcon class="w-4 h-4" />Nova estratégia
        </button>
      </div>

      <form v-else class="flex-1 min-h-0 flex flex-col" @submit.prevent="save">
        <div class="flex-1 overflow-y-auto p-4 flex flex-col gap-3">
          <label class="flex flex-col gap-1">
            <span class="label">Nome</span>
            <input v-model="draft.name" :class="input" maxlength="60" placeholder="Ex.: T15 juicado, Boss Xesht" required />
          </label>
          <div v-for="(component, index) in draft.components" :key="index" class="flex flex-col gap-2 p-3 rounded-lg bg-white/[0.03] ring-1 ring-white/[0.06]">
            <div class="flex items-center gap-2">
              <select :value="component.kind" :class="[input, 'w-40']" @change="changeKind(index, $event.target.value)">
                <option v-for="[kind, label] in KINDS" :key="kind" :value="kind">{{ label }}</option>
              </select>
              <span v-if="componentNeedsFix(component)" class="ml-auto font-mono text-[12px] text-amber-200">sem cotação, corrija</span>
              <span v-else-if="lineUnpriced(component)" class="ml-auto font-mono text-[12px] text-amber-200">sem cotação</span>
              <span v-else-if="lineCost(component) === null" class="ml-auto font-mono text-[12px] text-amber-200">valor alto demais</span>
              <span v-else class="ml-auto font-mono text-[12px] text-rose-300">{{ div(lineCost(component)) }} div</span>
              <button
                type="button"
                class="w-7 h-7 rounded-md flex items-center justify-center text-slate-400 hover:text-rose-300 hover:bg-rose-500/15"
                @click="draft.components.splice(index, 1)"
              >
                <TrashIcon class="w-4 h-4" />
              </button>
            </div>
            <div v-if="component.kind === 'catalog'" class="flex gap-2">
              <div class="flex-1 flex flex-col gap-1">
                <span class="label">Item</span>
                <ItemPicker v-model="component.item_id" :catalog="catalog" />
              </div>
              <label class="w-20 flex flex-col gap-1">
                <span class="label">Qtd/mapa</span>
                <input v-model.number="component.quantity" type="number" min="0" :max="COST_LIMITS.quantity" step="1" :class="input" />
              </label>
            </div>
            <div v-else class="flex gap-2">
              <label class="flex-1 flex flex-col gap-1">
                <span class="label">Nome</span>
                <input v-model="component.label" :class="input" maxlength="60" placeholder="Waystone T15…" required />
              </label>
              <label class="w-24 flex flex-col gap-1">
                <span class="label">Preço</span>
                <input v-model.number="component.price" type="number" min="0" :max="COST_LIMITS.price[component.unit]" step="any" :class="input" />
              </label>
              <label class="w-16 flex flex-col gap-1">
                <span class="label">Moeda</span>
                <select v-model="component.unit" :class="input">
                  <option value="ex">ex</option>
                  <option value="div">div</option>
                </select>
              </label>
              <label v-if="component.kind === 'tablet'" class="w-16 flex flex-col gap-1">
                <span class="label">Usos</span>
                <input v-model.number="component.uses" type="number" min="1" :max="COST_LIMITS.uses" step="1" :class="input" />
              </label>
              <label class="w-16 flex flex-col gap-1">
                <span class="label">Qtd</span>
                <input v-model.number="component.quantity" type="number" min="0" :max="COST_LIMITS.quantity" step="1" :class="input" />
              </label>
            </div>
            <div v-if="component.kind !== 'catalog' && quotes.length" class="flex flex-col gap-1">
              <span class="label">Cotação do cache (opcional)</span>
              <ItemPicker v-model="component.item_id" :catalog="quotes" />
              <span class="text-[11px] text-slate-400">
                {{
                  component.item_id && quoteById.get(component.item_id)?.value_divine > 0
                    ? 'Usa a cotação do cache no lugar do preço digitado.'
                    : component.item_id
                      ? 'Sem cotação no cache: vale o preço digitado.'
                      : 'Sem cotação escolhida: vale o preço digitado.'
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
        </div>
        <footer class="flex items-center justify-between gap-2 pl-4 pr-3 h-14 border-t border-white/[0.06]">
          <span v-if="missingItem" class="text-[12px] text-amber-300">Escolha os itens na lista do catálogo</span>
          <span v-else class="text-[12px] text-slate-300"
            >Custo por mapa <span class="font-mono text-[14px] text-rose-300">{{ div(draftTotal) }} div</span>
            <span :class="draftUnpriced ? 'ml-2 text-amber-200' : 'sr-only'" role="status">{{
              draftUnpriced ? costUnpricedText(draftUnpriced) : ''
            }}</span></span
          >
          <div class="flex gap-2">
            <button type="button" class="h-8 px-3 rounded-md text-[12px] text-slate-300 hover:bg-white/10" @click="draft = null">Cancelar</button>
            <button
              type="submit"
              :disabled="!canSave"
              class="h-8 px-4 rounded-md bg-gold/90 text-ink text-[12px] font-semibold hover:bg-gold disabled:opacity-40 disabled:cursor-not-allowed"
            >
              Salvar
            </button>
          </div>
        </footer>
      </form>
    </aside>
  </div>
</template>
