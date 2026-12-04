<script setup>
import { computed } from 'vue';
import { captureView } from '../capture.js';
import { t } from '../i18n/index.js';

// Estado da captura: base lida, lendo a volta, resultado, base antiga, falha (motivo + o que
// fazer) ou volta pendente. Fundo próprio, para ler sobre qualquer jogo; não pega foco.
// Variantes:
// - line: overlay estendido e compacto (texto + ação, até 2 linhas nos avisos);
// - compact: barra mínima (texto curto; nos avisos, a ação no lugar do motivo);
// - chip: cabeçalho da dashboard, só nos tons calmos (base, lendo, volta lida);
// - banner: faixa da dashboard, só nos avisos (falha, pendência, base antiga), texto inteiro.
const props = defineProps({
  capture: { type: Object, default: null },
  // O mapa atual usou base velha (o aviso de base antiga entra no indicador).
  stale: Boolean,
  inventoryFull: Boolean,
  entries: { type: Number, default: 0 },
  variant: { type: String, default: 'line' },
});
const view = computed(() => {
  if (props.inventoryFull) {
    const text = t('overlay.mascot.tip.fullInventory');
    return { tone: 'warn', text, short: text, action: t('overlay.capture.inventoryFullAction'), detail: t('overlay.capture.inventoryFullDetail') };
  }
  if (props.entries > 1) {
    const params = { count: props.entries };
    const text = t('overlay.capture.multipleEntries', params);
    return { tone: 'quiet', text, short: text, detail: t('overlay.capture.multipleEntriesDetail', params) };
  }
  return captureView(props.capture, { stale: props.stale });
});
const loud = computed(() => ['bad', 'warn'].includes(view.value?.tone));
const shown = computed(() => {
  if (!view.value) return false;
  if (props.variant === 'chip') return !loud.value;
  if (props.variant === 'banner') return loud.value;
  return true;
});
const TONES = {
  quiet: { dot: 'bg-slate-400', text: 'text-slate-200', box: 'bg-[#18181c]/85 ring-white/[0.08]' },
  busy: { dot: 'bg-sky-300 animate-pulse motion-reduce:animate-none', text: 'text-sky-100', box: 'bg-[#18181c]/85 ring-sky-300/25' },
  good: { dot: 'bg-emerald-400', text: 'text-emerald-200', box: 'bg-[#18181c]/85 ring-emerald-400/25' },
  warn: { dot: 'bg-amber-300', text: 'text-amber-100', box: 'bg-[#18181c]/90 ring-amber-300/40' },
  bad: { dot: 'bg-rose-400', text: 'text-rose-100', box: 'bg-[#18181c]/90 ring-rose-400/45' },
};
const BANNER = { warn: 'bg-amber-500/10 ring-amber-400/30 text-amber-100', bad: 'bg-rose-500/10 ring-rose-400/30 text-rose-100' };
const tone = computed(() => TONES[view.value?.tone] || TONES.quiet);
const text = computed(() => (props.variant === 'compact' || props.variant === 'chip' ? view.value.short : view.value.text));
const action = computed(() => (['line', 'banner'].includes(props.variant) ? view.value.action : null));
// Falha e pendência são avisos (leitor de tela anuncia já); o resto é status discreto.
const live = computed(() => (loud.value ? 'assertive' : 'polite'));
</script>

<template>
  <div
    v-if="shown && variant === 'banner'"
    :class="['flex items-center gap-2 px-4 py-1.5 ring-1 ring-inset text-[13px] leading-snug', BANNER[view.tone]]"
    :title="view.detail"
    role="status"
    :aria-live="live"
  >
    <span :class="['w-2 h-2 rounded-full shrink-0', tone.dot]" aria-hidden="true"></span>
    <span class="font-medium">{{ text }}</span>
    <span v-if="action" class="text-slate-100">· {{ action }}</span>
  </div>
  <div
    v-else-if="shown"
    :class="['flex items-center gap-1.5 min-w-0 max-w-full rounded-md ring-1 px-1.5 py-0.5 leading-snug select-none', tone.box]"
    :title="view.detail"
    role="status"
    :aria-live="live"
  >
    <span :class="['w-1.5 h-1.5 rounded-full shrink-0', action ? 'self-start mt-[0.45em]' : '', tone.dot]" aria-hidden="true"></span>
    <!-- Avisos quebram em até 2 linhas (a ação não pode sumir); o resto fica numa. -->
    <span :class="['min-w-0 font-medium', tone.text, action ? 'line-clamp-2' : 'truncate']" aria-hidden="true">
      {{ text
      }}<template v-if="action">
        · <span class="font-normal text-slate-100">{{ action }}</span></template
      >
    </span>
    <span class="sr-only">{{ view.detail }}</span>
  </div>
</template>
