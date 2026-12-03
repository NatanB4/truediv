<script setup>
import { computed, ref, useId } from 'vue';
import { useDialog } from './dialog.js';
import { unreadableReason } from './unreadableRuns.js';

const { view } = defineProps({ view: { type: Object, required: true } });
const { runs, confirmation, busy, feedback } = view;
const panel = ref(null);
const title = useId();
useDialog(panel, { close: view.close });
const writing = computed(() => ['unreadable_delete', 'unreadable_repair'].includes(busy.value));
const formatDate = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short', timeStyle: 'short', timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone });
const date = (iso) => (iso && Number.isFinite(Date.parse(iso)) ? formatDate.format(new Date(iso)) : 'Data e hora ilegíveis');
const button =
  'rounded-md px-3 py-1.5 text-xs font-medium ring-1 ring-white/15 hover:bg-white/10 focus-visible:outline-2 focus-visible:outline-gold disabled:opacity-50';
</script>

<template>
  <div class="absolute inset-0 z-[75] grid place-items-center bg-black/60 p-5">
    <section
      ref="panel"
      role="dialog"
      aria-modal="true"
      :aria-labelledby="title"
      class="flex max-h-full w-[540px] max-w-full flex-col overflow-hidden rounded-xl bg-ink shadow-2xl ring-1 ring-white/15"
    >
      <header class="flex items-center justify-between gap-3 border-b border-white/10 p-4">
        <h2 :id="title" class="text-base font-semibold text-slate-100">Mapas ilegíveis</h2>
        <button type="button" :class="button" :disabled="writing" @click="view.close">Fechar</button>
      </header>
      <div class="min-h-0 overflow-y-auto p-4 text-sm">
        <p v-if="feedback" class="mb-3 text-amber-200" role="status">{{ feedback }}</p>
        <p v-if="runs === null && busy === 'unreadable_runs'" role="status">Carregando mapas…</p>
        <p v-else-if="runs?.length === 0">Não há mapas ilegíveis nesta seleção.</p>
        <ul v-else-if="runs" class="space-y-3">
          <li v-for="run in runs" :key="run.key" class="rounded-lg border border-white/10 p-3">
            <h3 class="break-words font-semibold text-slate-100">{{ run.area || 'Área ilegível' }}</h3>
            <p class="text-xs tabular-nums text-slate-300">{{ date(run.started_at) }}</p>
            <p class="mt-2 text-slate-200">{{ unreadableReason(run.reason) }}</p>
            <p v-if="!run.can_repair" class="mt-1 text-xs text-slate-300">A soma dos itens não corrige esse problema.</p>
            <div v-if="confirmation?.run.key === run.key" class="mt-3 space-y-2">
              <template v-if="confirmation.maps === 1">
                <p class="text-amber-200">Excluir 1 mapa? Não dá para desfazer.</p>
                <div class="flex flex-wrap gap-2">
                  <button type="button" :class="button" :disabled="Boolean(busy)" @click="confirmation = null">Cancelar</button>
                  <button type="button" :class="[button, 'text-rose-300']" :disabled="Boolean(busy)" @click="view.remove">
                    {{ busy === 'unreadable_delete' ? 'Excluindo…' : 'Confirmar exclusão' }}
                  </button>
                </div>
              </template>
              <p v-else role="status">Conferindo o mapa…</p>
            </div>
            <div v-else class="mt-3 flex flex-wrap gap-2">
              <button v-if="run.can_repair" type="button" :class="button" :disabled="Boolean(busy)" @click="view.repair(run)">
                {{ view.isRepairing(run.key) ? 'Corrigindo…' : 'Usar a soma dos itens' }}
              </button>
              <button type="button" :class="[button, 'text-rose-300']" :disabled="Boolean(busy)" @click="view.preview(run)">Excluir o mapa</button>
            </div>
          </li>
        </ul>
        <button v-if="feedback && runs === null && !busy" type="button" :class="[button, 'mt-3']" @click="view.refresh">Atualizar lista</button>
      </div>
    </section>
  </div>
</template>
