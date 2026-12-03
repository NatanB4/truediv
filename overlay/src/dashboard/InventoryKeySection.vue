<script setup>
// L1: tecla do inventário configurável à mão. O TrueDiv só envia a tecla depois que o jogador
// confirma que ela abre o inventário no jogo dele; nunca envia Esc ou Enter. Não lê os arquivos do jogo.
import { computed, ref, useId } from 'vue';
import { inventoryKeyName } from '../engineHealth.js';
import { KEY_RISK_ACK } from '../keyRisk.js';
import KeyRiskNotice from './KeyRiskNotice.vue';

const props = defineProps({
  // state.health.inventory_key: { key, confirmed }
  current: { type: Object, default: null },
  fallback: { type: String, default: 'I' },
});
const emit = defineEmits(['save']);

const keyId = useId();
const confirmId = useId();
const riskId = useId();
const typed = ref(props.current?.key || props.fallback);
const confirmed = ref(false);
const name = computed(() => inventoryKeyName(typed.value));
const canSave = computed(() => Boolean(name.value) && confirmed.value);

// Pressionar a tecla no campo também vale (Tab e Esc seguem o comportamento normal da janela).
// Modificadores e teclas mortas não viram texto (B6 do QA de abuso da interface: o campo ficava "Shift" ou "Dead"), e
// Ctrl/⌘ + tecla segue o normal (colar, copiar); o valor colado passa pela mesma validação.
const IGNORED = new Set(['Shift', 'Control', 'Alt', 'AltGraph', 'Meta', 'CapsLock', 'Dead', 'Process', 'Unidentified']);
function onKey(event) {
  // Ctrl/⌘ + tecla segue o normal (colar); AltGr chega como Ctrl + Alt no Windows e passa pela regra abaixo.
  const shortcut = (event.ctrlKey || event.metaKey) && !event.altKey;
  if (event.key === 'Tab' || event.key === 'Escape' || shortcut) return;
  event.preventDefault();
  if (IGNORED.has(event.key)) return;
  if (event.key === 'Backspace' || event.key === 'Delete') typed.value = '';
  else if (inventoryKeyName(event.key)) typed.value = inventoryKeyName(event.key);
  else if (event.key.length === 1) typed.value = event.key; // caractere inválido: o aviso explica
  // Setas, PageUp e outras teclas com nome: não viram texto ("Arr", "Pag").
}
function save() {
  if (!canSave.value) return;
  emit('save', { key: name.value, confirmed: true });
  confirmed.value = false;
}
</script>

<template>
  <section class="flex flex-col gap-2">
    <span class="label">Tecla do inventário</span>
    <p class="text-[12px] text-slate-300">
      <template v-if="current?.confirmed">
        Confirmada: <strong class="text-slate-100">{{ current.key }}</strong>. O TrueDiv abre e fecha o inventário com ela na volta do mapa.
      </template>
      <template v-else>Não confirmada: o TrueDiv não envia tecla e só lê o inventário quando você o abre.</template>
    </p>
    <div class="flex items-center gap-2">
      <label :for="keyId" class="text-[12px] text-slate-300">Tecla</label>
      <input
        :id="keyId"
        v-model="typed"
        class="w-14 h-8 rounded-md bg-white/[0.06] ring-1 ring-white/10 text-center text-slate-100 uppercase"
        maxlength="3"
        autocomplete="off"
        :aria-invalid="!name"
        @keydown="onKey"
      />
      <span :class="!name ? 'text-[12px] text-amber-300/90' : 'sr-only'" role="status"
        ><template v-if="!name">Use uma letra, um número ou F1–F12.</template></span
      >
    </div>
    <!-- Vale para quem vai ligar e para quem já tem a tecla salva: fica junto dos dois botões. -->
    <KeyRiskNotice :id="riskId" />
    <label :for="confirmId" class="flex items-start gap-2 text-[12px] text-slate-300">
      <input :id="confirmId" v-model="confirmed" type="checkbox" class="mt-0.5" :aria-describedby="riskId" />
      <span
        >{{ KEY_RISK_ACK }} Conferi nas opções de teclas do jogo que esta é a tecla que abre o inventário no meu jogo. Outra tecla abriria outro painel, que o
        TrueDiv não fecha.</span
      >
    </label>
    <div class="flex gap-2">
      <button
        class="h-8 px-4 rounded-md bg-gold/90 text-ink text-[12px] font-semibold hover:bg-gold disabled:opacity-40 disabled:cursor-not-allowed"
        :disabled="!canSave"
        :aria-describedby="riskId"
        @click="save"
      >
        Salvar tecla
      </button>
      <button
        v-if="current?.confirmed"
        class="px-3 h-8 rounded-md bg-white/[0.06] hover:bg-white/10 text-slate-100 text-[12px]"
        :aria-describedby="riskId"
        @click="emit('save', { key: null, confirmed: true })"
      >
        Não enviar tecla
      </button>
    </div>
  </section>
</template>
