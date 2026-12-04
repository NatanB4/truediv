<script setup>
import { t } from '../i18n/index.js';

import { computed, ref, watch } from 'vue';
import { injectReducedMotion, useBoom, useCountUp } from '../effects.js';
import { signed } from '../format.js';
import Uncertain from './Uncertain.vue';

// Lucro do mapa com contagem animada e feedback por faixa dentro da mesma run.
const props = defineProps({
  value: { type: Number, default: 0 },
  reveal: { type: Object, default: null },
  celebrated: Boolean,
  // O total de loot permite distinguir um drop de um ajuste no custo.
  trigger: { type: Number, default: 0 },
  runKey: { type: [Number, String], default: null },
  icon: { type: String, default: null },
  size: { type: String, default: 'text-[2.5em]' },
  leading: { type: String, default: 'leading-none' },
  iconSize: { type: String, default: 'w-[22px] h-[22px] translate-y-px' },
  gap: { type: String, default: 'gap-1' },
  // Mapa ativo sem loot lido: o saldo é só o custo de entrada, fica neutro (não é prejuízo).
  pending: Boolean,
  // Confiança do lucro do mapa: "~" (estimado) ou "?" (incompleto) junto do número.
  confidence: { type: Object, default: null },
});
const target = computed(() => props.reveal?.value ?? props.value);
// Outro mapa (runKey novo): o número salta, sem contar a partir do mapa anterior.
const shown = useCountUp(
  () => target.value,
  () => props.reveal?.duration,
  () => props.runKey,
);
const reducedMotion = injectReducedMotion();
const parts = computed(() => {
  const text = signed(reducedMotion.value ? target.value : shown.value);
  const dot = text.indexOf('.');
  return dot === -1 ? [text, '', ''] : [text.slice(0, dot), '.', text.slice(dot + 1)];
});
const boom = useBoom();
const number = ref(null);
watch(
  [() => props.runKey, () => props.trigger, () => props.pending, () => Boolean(props.reveal)],
  ([key, loot, pending, revealing], [oldKey, oldLoot, , wasRevealing]) => {
    if (key == null || key !== oldKey || pending) {
      boom.reset();
      return;
    }
    const gain = loot - oldLoot;
    if (!revealing && !wasRevealing && gain > 1e-9) boom.fire(gain);
  },
);

const landed = ref(false);
const jackpotReady = computed(() => props.reveal?.pulse === true && shown.value === target.value);
watch([jackpotReady, reducedMotion], ([ready, reduce], [wasReady]) => {
  if (!ready || reduce) landed.value = false;
  else if (!wasReady) landed.value = true;
});
watch(
  boom.particles,
  () => {
    // Um ganho pode chegar enquanto a animação anterior ainda está ativa.
    if (!boom.pulse.value && !boom.shake.value) return;
    const feedback = number.value?.getAnimations().find((animation) => animation.animationName === 'profit-feedback');
    if (feedback) feedback.currentTime = 0;
  },
  { flush: 'post' },
);
</script>

<template>
  <span :class="['profit-effect relative inline-flex items-baseline font-mono font-medium', leading, size]" :data-tier="boom.tier.value">
    <span
      ref="number"
      :class="[
        'boom-value',
        !pending && (reducedMotion ? target : shown) < 0 ? 'text-profit-loss' : celebrated ? 'text-profit-celebration' : 'text-profit-neutral',
        {
          'boom-pulse': boom.pulse.value,
          'boom-shake': boom.shake.value,
          'profit-landed': landed,
          'profit-neon': celebrated && target > 0,
        },
      ]"
      :style="{ '--profit-shift': boom.shift.value }"
      :title="pending ? t('overlay.profit.entryCostLootCapturedReturnHideout') : t('overlay.profit.netProfitMap')"
      ><Uncertain :confidence="pending ? null : confidence"
        ><span :key="runKey ?? 'idle'" :class="[!reducedMotion && 't-digit-group is-animating']"
          ><span class="t-digit">{{ parts[0] }}</span
          ><span v-if="parts[1]" class="t-digit" data-stagger="1">{{ parts[1] }}</span
          ><span v-if="parts[2]" class="t-digit" data-stagger="2">{{ parts[2] }}</span></span
        ></Uncertain
      ></span
    >
    <span class="profit-tier-dot" aria-hidden="true"></span>
    <span class="particle-layer" aria-hidden="true">
      <span v-for="p in boom.particles.value" :key="p.id" :class="['particle', `particle-${p.tier}`]" :style="p.style"></span>
    </span>
  </span>
</template>
