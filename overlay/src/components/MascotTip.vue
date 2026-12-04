<script setup>
import { t } from '../i18n/index.js';

// Balão da dica do mascote. Não pega foco: nada de autofocus, e os botões não
// guardam o foco ao clicar (o overlay nunca tira o foco do PoE 2; a janela do
// Electron já é focusable: false).
import { BellSlashIcon, XMarkIcon } from '@heroicons/vue/24/outline';
import { MASCOT_NAME, TIP_LABEL_KEYS } from '../mascot-texts.js';

const tipName = (kind) => t(Object.hasOwn(TIP_LABEL_KEYS, kind) ? TIP_LABEL_KEYS[kind] : 'overlay.mascot.thisTip');

defineProps({
  // Fala de nextTip() ({ kind, level, text, silent }) ou null. Fala calada (silent) não abre balão.
  tip: { type: Object, default: null },
  // Lado em que fica o mascote: a ponta do balão aponta para ele.
  pointer: { type: String, default: 'left' },
});
// `hold`: o mouse entrou (true) ou saiu (false) do balão. Quem conta o tempo da fala
// (useMascot.hold) não deixa ela vencer debaixo do mouse.
defineEmits(['close', 'mute', 'silence', 'hold']);
</script>

<template>
  <!-- A região viva existe sempre; só o conteúdo entra e sai (o leitor anuncia a troca). -->
  <div class="min-w-0" role="status" aria-live="polite" aria-atomic="true">
    <Transition name="tip">
      <div
        v-if="tip && !tip.silent"
        :key="tip.key"
        :class="[
          'tip-bubble relative min-w-0 rounded-xl ring-1 bg-[#111114]/95 px-2.5 py-1.5 leading-snug shadow-xl',
          tip.level === 'alert' ? 'ring-amber-400/30 text-amber-100' : 'ring-white/15 text-slate-200',
          `tip-bubble--${pointer}`,
        ]"
        data-interactive="true"
        @mouseenter="$emit('hold', true)"
        @mouseleave="$emit('hold', false)"
      >
        <div class="flex items-start gap-1">
          <p class="flex-1 min-w-0 m-0 pt-0.5">
            <span class="sr-only">{{ t(tip.level === 'alert' ? 'overlay.mascot.noticeSpeaker' : 'overlay.mascot.tipSpeaker', { name: MASCOT_NAME }) }}</span>{{
              tip.text
            }}
          </p>
          <button
            class="shrink-0 w-6 h-6 -my-0.5 rounded flex items-center justify-center text-slate-300 hover:text-slate-100 hover:bg-white/10"
            :title="t('overlay.mascot.silenceSession')"
            :aria-label="t('overlay.mascot.silenceSession')"
            @mousedown.prevent
            @click="$emit('silence')"
          >
            <BellSlashIcon class="w-3.5 h-3.5" />
          </button>
          <button
            class="shrink-0 w-6 h-6 -my-0.5 -mr-1.5 rounded flex items-center justify-center text-slate-300 hover:text-slate-100 hover:bg-white/10"
            :title="t('overlay.stats.closeTip')"
            :aria-label="t('overlay.stats.closeTip')"
            @mousedown.prevent
            @click="$emit('close', tip)"
          >
            <XMarkIcon class="w-3.5 h-3.5" />
          </button>
        </div>
        <!-- O balão tem fundo próprio (95%): o texto não depende da opacidade escolhida para o overlay. -->
        <button
          class="mt-0.5 min-h-6 text-[1em] text-slate-300 underline-offset-2 hover:text-slate-100 hover:underline"
          :title="t('overlay.mascot.hideTipTitle', { tip: tipName(tip.kind) })"
          @mousedown.prevent
          @click="$emit('mute', tip.kind)"
        >
          {{ t('overlay.mascot.hideTip') }}
        </button>
      </div>
    </Transition>
  </div>
</template>

<style scoped>
/* Texto de 12 px × a escala do usuário, como os rótulos do overlay (`--ov-scale` vem da raiz
   do overlay; fora dele, 12 px). */
.tip-bubble {
  font-size: calc(12px * var(--ov-scale, 1));
}

/* Ponta do balão (6 px), na mesma cor do fundo, apontando para o mascote. */
.tip-bubble::before {
  content: '';
  position: absolute;
  width: 8px;
  height: 8px;
  background: inherit;
  transform: rotate(45deg);
}
.tip-bubble--left::before {
  left: -4px;
  top: 12px;
  box-shadow: -1px 1px 0 rgb(255 255 255 / 0.15);
}
.tip-bubble--right::before {
  right: -4px;
  top: 12px;
  box-shadow: 1px -1px 0 rgb(255 255 255 / 0.15);
}
.tip-bubble--down::before {
  left: 14px;
  bottom: -4px;
  box-shadow: 1px 1px 0 rgb(255 255 255 / 0.15);
}

/* O balão brota do lado do Breu: entra desacelerando em 250 ms e sai acelerando em 167 ms
   (os mesmos tempos do resto do app). */
.tip-bubble--left {
  transform-origin: left 16px;
}
.tip-bubble--right {
  transform-origin: right 16px;
}
.tip-bubble--down {
  transform-origin: 18px bottom;
}
.tip-enter-active {
  transition:
    opacity 250ms cubic-bezier(0, 0, 0, 1),
    transform 250ms cubic-bezier(0, 0, 0, 1);
}
.tip-leave-active {
  transition:
    opacity 167ms cubic-bezier(1, 0, 1, 1),
    transform 167ms cubic-bezier(1, 0, 1, 1);
}
.tip-enter-from,
.tip-leave-to {
  opacity: 0;
  transform: translateY(2px) scale(0.96);
}

@media (prefers-reduced-motion: reduce) {
  .tip-enter-active,
  .tip-leave-active {
    transition: none;
  }
}
</style>
