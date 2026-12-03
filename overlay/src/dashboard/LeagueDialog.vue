<script setup>
// Escolha da liga (W7): o jogador diz em qual liga joga; o TrueDiv nunca escolhe por ele.
// Confirmar a liga em uso não mexe em nada. Trocar muda de economia: o efeito fica escrito
// antes do botão (a próxima leitura vira a base, cotações da liga nova).
import { computed, ref, useId } from 'vue';
import { XMarkIcon } from '@heroicons/vue/24/outline';
import { quoteTime } from '../format.js';
import { leagueOptions } from '../league.js';
import { useDialog, useBackdrop } from './dialog.js';

const props = defineProps({
  // state.league do motor.
  league: { type: Object, required: true },
  mapOpen: Boolean,
});
const emit = defineEmits(['close', 'choose']);
const backdrop = useBackdrop(() => emit('close'));

const panel = ref(null);
const titleId = useId();
const textId = useId();
useDialog(panel, { close: () => emit('close') });

const options = computed(() => leagueOptions(props.league));
const chosen = ref(props.league.id ?? null);
const includeSession = ref(true);
const current = computed(() => props.league.id ?? null);
const changing = computed(() => chosen.value != null && chosen.value !== current.value);
const selectedOption = computed(() => options.value.find((option) => option.id === chosen.value));
const chosenName = computed(() => selectedOption.value?.name || '');
// Mapas fechados da sessão ativa feitos nesta liga antes da confirmação: o jogador decide se ela vale para eles.
const earlier = computed(() => (changing.value || props.league.confirmed ? 0 : props.league.unconfirmed_maps || 0));
const canSubmit = computed(() => selectedOption.value?.listed === true && (changing.value || !props.league.confirmed));
const submitText = computed(() => {
  if (!selectedOption.value) return 'Confirmar';
  if (changing.value) return `Trocar para ${chosenName.value}`;
  return props.league.confirmed ? 'Já é a liga em uso' : `Confirmar ${chosenName.value}`;
});
const quotesText = (option) => {
  if (!option.listed) return 'fora da lista do servidor';
  return option.fetched_at ? `cotações de ${quoteTime(option.fetched_at)}` : 'ainda sem cotações';
};
function submit() {
  if (!canSubmit.value) return;
  emit('choose', { league: chosen.value, ...(earlier.value && includeSession.value ? { include_session: true } : {}) });
}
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
      class="modal-panel w-[460px] max-w-full max-h-full flex flex-col rounded-xl bg-ink ring-1 ring-white/10 shadow-2xl overflow-hidden text-[13px]"
      @submit.prevent="submit"
    >
      <header class="flex items-center justify-between gap-3 pl-5 pr-2 h-12 border-b border-white/[0.06] shrink-0">
        <h2 :id="titleId" class="text-[14px] font-semibold text-slate-100">Em qual liga você joga?</h2>
        <button
          type="button"
          class="w-8 h-8 rounded-md flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/10"
          title="Fechar (Esc)"
          aria-label="Fechar"
          @click="emit('close')"
        >
          <XMarkIcon class="w-4 h-4" />
        </button>
      </header>

      <div class="flex-1 min-h-0 overflow-y-auto px-5 py-4 flex flex-col gap-3">
        <p :id="textId" class="text-slate-300">
          Cada liga é uma economia: as cotações, o lucro e as estatísticas valem só para ela. O TrueDiv usa a liga que você marcar aqui e grava essa liga em
          cada mapa.
        </p>
        <fieldset class="flex flex-col gap-1">
          <legend class="label mb-1">Ligas com cotação</legend>
          <label
            v-for="option in options"
            :key="option.id"
            :class="[
              'flex items-center gap-3 px-3 py-2 rounded-lg ring-1 cursor-pointer transition-colors',
              chosen === option.id ? 'bg-gold/[0.08] ring-gold/50' : 'bg-white/[0.03] ring-white/[0.06] hover:bg-white/[0.06]',
            ]"
          >
            <input
              v-model="chosen"
              type="radio"
              name="league"
              :value="option.id"
              class="accent-gold w-4 h-4 shrink-0"
              :data-autofocus="chosen === option.id || null"
            />
            <span class="min-w-0 flex-1 flex flex-col">
              <span class="text-slate-100 truncate"
                >{{ option.name }}<span v-if="option.id === current" class="ml-2 px-2 rounded bg-white/10 text-[11px] text-slate-200">em uso</span></span
              >
              <span :class="['text-[11px]', option.listed && option.fetched_at ? 'text-slate-300' : 'text-amber-200']">{{ quotesText(option) }}</span>
            </span>
          </label>
          <p v-if="!options.length" class="text-slate-300">Nenhuma liga conhecida ainda. A lista de ligas vem do servidor de cotações.</p>
        </fieldset>
        <p v-if="!league.available?.length" class="text-[12px] text-amber-200" role="status">
          Sem a lista de ligas do servidor: não dá para confirmar nem trocar a liga.
        </p>
        <p v-else-if="!selectedOption?.listed" class="text-[12px] text-slate-300" role="status">Escolha uma liga da lista para confirmar.</p>

        <p v-if="changing && canSubmit" class="px-3 py-2 rounded-lg bg-amber-500/10 text-amber-100 text-[12px]" role="status">
          Ao trocar para <strong>{{ chosenName }}</strong>, a próxima leitura do inventário vira a base e as cotações passam a ser as dessa liga.
          <template v-if="mapOpen">{{ current ? 'O mapa aberto será fechado.' : 'O mapa aberto pode ser fechado.' }}</template>
          Os mapas já feitos continuam com a liga em que foram gravados.
        </p>
        <label v-else-if="earlier" class="flex items-start gap-2 text-slate-300 cursor-pointer select-none">
          <input v-model="includeSession" type="checkbox" class="accent-gold w-4 h-4 mt-0.5 shrink-0" />
          <span
            >Vale também para {{ earlier === 1 ? 'o mapa' : `os ${earlier} mapas` }} desta sessão {{ earlier === 1 ? 'feito' : 'feitos' }} antes de eu
            confirmar.</span
          >
        </label>
      </div>

      <footer class="flex items-center justify-end gap-2 px-5 py-3 border-t border-white/[0.06] shrink-0">
        <button
          type="button"
          class="h-8 px-3 rounded-md text-[13px] text-slate-200 bg-white/[0.06] ring-1 ring-white/10 hover:bg-white/10"
          @click="emit('close')"
        >
          Cancelar
        </button>
        <button type="submit" :disabled="!canSubmit" class="h-8 px-3 rounded-md text-[13px] font-medium bg-gold/90 text-ink hover:bg-gold disabled:opacity-50">
          {{ submitText }}
        </button>
      </footer>
    </form>
  </div>
</template>
