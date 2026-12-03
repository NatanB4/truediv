<script setup>
import { nextTick, ref, useId } from 'vue';

// Configurações › Privacidade: envio opcional do recorte rotulado (desligado por padrão).
// Na primeira vez que liga, o texto de consentimento aparece antes de valer.
const props = defineProps({
  labelUpload: Boolean,
});
const emit = defineEmits(['label-upload']);

const CONSENT_KEY = 'truediv.labelUploadConsent';
const switchId = useId();
const consentId = useId();
const asking = ref(false);
const consentText = ref(null);

async function toggle() {
  if (props.labelUpload) return emit('label-upload', false);
  if (localStorage.getItem(CONSENT_KEY) === '1') return emit('label-upload', true);
  asking.value = true;
  await nextTick();
  consentText.value?.focus(); // foco no texto, não no "sim": nada liga sem escolha explícita
}
// Os dois botões iguais: o consentimento não empurra para o "sim".
const choice =
  'h-8 px-3 rounded-md text-[12px] text-slate-200 ring-1 ring-white/10 hover:bg-white/[0.06] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold/70';
function agree() {
  localStorage.setItem(CONSENT_KEY, '1');
  asking.value = false;
  emit('label-upload', true);
}
</script>

<template>
  <section class="flex flex-col gap-4">
    <h3 class="text-[13px] font-semibold text-slate-100">Privacidade</h3>
    <div class="flex items-start justify-between gap-4">
      <div class="flex flex-col gap-1 min-w-0">
        <label :for="switchId" class="text-[13px] text-slate-200">Enviar recortes rotulados</label>
        <span class="text-[12px] leading-snug text-slate-300"
          >Quando você diz qual é um item não lido, o recorte daquela célula ajuda o leitor a reconhecer o item. Desligado: nada sai do seu PC.</span
        >
      </div>
      <button
        :id="switchId"
        role="switch"
        :aria-checked="labelUpload"
        :aria-describedby="asking ? consentId : undefined"
        :class="[
          'relative shrink-0 w-10 h-6 rounded-full transition-colors motion-reduce:transition-none focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold/70',
          labelUpload ? 'bg-emerald-500/80' : 'bg-white/15',
        ]"
        @click="toggle"
      >
        <span
          :class="[
            'absolute top-1 left-1 w-4 h-4 rounded-full bg-white shadow transition-transform motion-reduce:transition-none',
            labelUpload && 'translate-x-4',
          ]"
        ></span>
      </button>
    </div>
    <div
      v-if="asking"
      :id="consentId"
      class="flex flex-col gap-3 rounded-lg bg-white/[0.03] ring-1 ring-white/10 p-3"
      role="group"
      aria-label="Consentimento do envio de recortes"
    >
      <p ref="consentText" tabindex="-1" class="text-[12px] leading-relaxed text-slate-300 focus:outline-none">
        Ao ligar, cada item não lido que você rotular manda ao servidor do TrueDiv só o recorte daquela célula (64×64 pixels), o item escolhido, a quantidade, a
        resolução da tela e a versão do catálogo. Nunca o print inteiro, nome de conta ou de personagem, e o IP não é guardado. O envio é anônimo (um id desta
        instalação, embaralhado no servidor) e serve só para melhorar o reconhecimento. Você pode desligar quando quiser; o que já foi enviado fica no servidor.
      </p>
      <div class="flex justify-end gap-2">
        <button :class="choice" @click="asking = false">Agora não</button>
        <button :class="choice" @click="agree">Aceitar e ligar</button>
      </div>
    </div>
  </section>
</template>
