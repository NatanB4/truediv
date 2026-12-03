<script setup>
// Passo de primeiro uso do Client.txt: aparece quando a busca automática não achou o arquivo (ou ele
// existe vazio). Explica para que serve, ensina a achar (Steam e cliente da GGG) e oferece buscar de
// novo ou escolher o arquivo. A resposta fica aqui; só no sucesso (o cartão some) ela sobe para a
// StartupCheck, que leva o foco junto.
import { computed, nextTick, ref, useId } from 'vue';
import { clientLogNeed, installHint, useClientLog } from '../clientLog.js';

const emit = defineEmits(['note']);
const { status, busy, search, choose, recheck } = useClientLog();
const titleId = useId();
const need = computed(() => clientLogNeed(status.value));
const install = computed(() => installHint(status.value));
const result = ref(null); // { ok, message }
// Sem pista de onde está o jogo, escolher o arquivo é o caminho principal; com pista (pasta do jogo achada
// ou arquivo vazio), procurar ou conferir de novo depois de abrir o jogo.
const chooseFirst = computed(() => need.value === 'missing' && !install.value);
const retry = computed(() =>
  need.value === 'empty'
    ? { label: 'Conferir de novo', busyLabel: 'Conferindo…', call: recheck }
    : { label: 'Procurar de novo', busyLabel: 'Procurando…', call: search },
);
// O primário vem antes (na tela e na ordem do Tab).
const buttons = computed(() => {
  const list = [
    { id: 'retry', label: retry.value.label, call: retry.value.call, primary: !chooseFirst.value },
    { id: 'choose', label: 'Escolher o arquivo', call: choose, primary: chooseFirst.value },
  ];
  return chooseFirst.value ? list.reverse() : list;
});
const STILL_EMPTY = 'O Client.txt continua vazio. Abra o jogo uma vez e confira de novo.';
const NOW_READY = 'O Client.txt já tem dados. Tudo certo.';

// Sem `disabled` durante a busca: o botão manteria o foco do teclado (aria-disabled + guarda aqui).
async function act(call) {
  if (busy.value) return;
  const wasEmpty = need.value === 'empty';
  result.value = null;
  const reply = await call();
  await nextTick();
  const message = reply.message || (wasEmpty ? (need.value ? STILL_EMPTY : NOW_READY) : '');
  if (!message) return;
  if (!need.value) emit('note', message);
  else result.value = { ok: reply.ok ?? !need.value, message };
}

const primary = 'h-8 px-4 rounded-md bg-gold/90 text-ink font-semibold hover:bg-gold aria-disabled:opacity-50 aria-disabled:cursor-wait';
const secondary = 'h-8 px-4 rounded-md bg-white/[0.06] hover:bg-white/10 text-slate-100 aria-disabled:opacity-50';
</script>

<template>
  <section
    v-if="need"
    class="rounded-lg bg-amber-400/[0.06] ring-1 ring-amber-300/20 p-4 flex flex-col gap-3 text-[12px] text-slate-300"
    :aria-labelledby="titleId"
  >
    <h2 :id="titleId" class="text-[14px] font-semibold text-slate-100">
      {{ need === 'empty' ? 'O Client.txt ainda está vazio' : 'Onde está o Client.txt?' }}
    </h2>
    <p>O TrueDiv lê o Client.txt do jogo para saber quando você entra e sai de um mapa.</p>

    <template v-if="need === 'missing'">
      <p>Não achamos o arquivo nos lugares de costume. Mostre onde ele está:</p>
      <div class="grid grid-cols-[repeat(auto-fit,minmax(220px,1fr))] gap-4">
        <div class="flex flex-col gap-1">
          <h3 class="font-semibold text-slate-100">Steam</h3>
          <ol class="list-decimal pl-4 flex flex-col gap-0.5">
            <li>Na biblioteca, clique com o botão direito em <strong class="text-slate-100">Path of Exile 2</strong>.</li>
            <li>Gerenciar → Procurar arquivos locais.</li>
            <li>Abra a pasta <strong class="text-slate-100">logs</strong>, clique na barra de endereço e copie (Ctrl+C).</li>
            <li>
              Aqui, clique em <strong class="text-slate-100">Escolher o arquivo</strong>, cole o endereço (Ctrl+V) e escolha o
              <strong class="text-slate-100">Client.txt</strong>.
            </li>
          </ol>
        </div>
        <div class="flex flex-col gap-1">
          <h3 class="font-semibold text-slate-100">Cliente da GGG</h3>
          <ol class="list-decimal pl-4 flex flex-col gap-0.5">
            <li>Clique com o botão direito no atalho do jogo e escolha <strong class="text-slate-100">Abrir local do arquivo</strong>.</li>
            <li>Abra a pasta <strong class="text-slate-100">logs</strong>, clique na barra de endereço e copie (Ctrl+C).</li>
            <li>
              Aqui, clique em <strong class="text-slate-100">Escolher o arquivo</strong>, cole o endereço (Ctrl+V) e escolha o
              <strong class="text-slate-100">Client.txt</strong>.
            </li>
          </ol>
        </div>
      </div>
      <p v-if="install" class="text-amber-200">
        Achamos o jogo em <span class="break-all">{{ install }}</span>, mas sem o Client.txt. Abra o jogo uma vez, volte aqui e clique em Procurar de novo.
      </p>
    </template>
    <p v-else class="text-amber-200">O arquivo existe, mas o jogo ainda não escreveu nele. Abra o jogo uma vez e volte aqui.</p>

    <p class="text-slate-400 break-all">Procuramos em: {{ status.path }}</p>
    <div class="flex flex-wrap gap-2">
      <button
        v-for="button in buttons"
        :key="button.id"
        :class="button.primary ? primary : secondary"
        :aria-disabled="Boolean(busy)"
        :aria-busy="button.id === 'retry' && busy === 'search'"
        @click="act(button.call)"
      >
        {{ button.id === 'retry' && busy === 'search' ? retry.busyLabel : button.label }}
      </button>
    </div>
    <p :class="!result?.message ? 'sr-only' : ['text-[12px]', result.ok === false ? 'text-amber-200' : 'text-slate-300']" role="status">
      {{ result?.message }}
    </p>
  </section>
</template>
