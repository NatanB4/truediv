<script setup>
import { t } from '../../i18n/index.js';

import { computed, onBeforeUpdate, onUpdated, ref } from 'vue';
import BrandLogo from '../../components/BrandLogo.vue';
import { fixed, signed } from '../../format.js';
import { OUTLINE_BELOW } from '../../settings.js';

const props = defineProps({
  mode: { type: String, default: 'extended' },
  theme: { type: String, default: 'original' },
  opacity: { type: Number, default: 0.92 },
  fontScale: { type: Number, default: 1 },
  motion: { type: String, default: 'full' },
  animKey: { type: Number, default: 0 },
});

const reduced = computed(() => props.motion === 'reduced');
const fontSize = computed(() => 13 * props.fontScale);

const backgroundStyle = computed(() => {
  const a = props.opacity;
  return props.theme === 'black'
    ? { background: `rgba(9, 9, 11, ${a})` }
    : { background: `linear-gradient(180deg, rgba(17, 22, 32, ${a}), rgba(10, 13, 20, ${a}))` };
});

const outlineClass = computed(() => (props.opacity < OUTLINE_BELOW ? 'text-outline' : ''));

const card = ref(null);
let previousSize;
let previousRect;

onBeforeUpdate(() => {
  const el = card.value;
  if (!el || reduced.value || globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
    previousSize = null;
    return;
  }
  previousSize = [el.offsetWidth, el.offsetHeight];
  previousRect = el.getBoundingClientRect();
});

onUpdated(() => {
  const el = card.value;
  if (!previousSize || !el?.offsetWidth || !el.offsetHeight) return;
  if (previousSize[0] === el.offsetWidth && previousSize[1] === el.offsetHeight) return;

  // O layout assume o tamanho final imediatamente. A transformação começa na caixa que já estava visível.
  el.style.transition = 'none';
  el.style.transform = 'none';
  const current = el.getBoundingClientRect();
  if (current.width && current.height) {
    const scaleX = previousRect.width / current.width;
    const scaleY = previousRect.height / current.height;
    const left = ((previousRect.left - current.left) * el.offsetWidth) / current.width;
    const top = ((previousRect.top - current.top) * el.offsetHeight) / current.height;
    el.style.transform = `translate(${left}px, ${top}px) scale(${scaleX}, ${scaleY})`;
    el.getBoundingClientRect();
  }
  el.style.removeProperty('transition');
  el.style.removeProperty('transform');
});

const decimal = computed(() => fixed(0, 1).replace(/\d/g, ''));
const SAMPLE_LOOT = [
  { name: 'Divine Orb', qty: 1, val: 1 },
  { name: 'Exalted Orb', qty: 42, val: 0.84 },
  { name: 'Chaos Orb', qty: 18, val: 0.36 },
];
</script>

<template>
  <!-- Modo Mínimo: barra horizontal fiel ao OverlayPreviewCard.vue -->
  <div
    v-if="mode === 'minimal'"
    ref="card"
    :class="[
      'relative inline-flex items-center gap-[0.65em] px-[0.85em] py-[0.55em] rounded-xl ring-1 ring-white/15 shadow-xl whitespace-nowrap select-none',
      !reduced && 't-resize',
      outlineClass,
    ]"
    :style="[backgroundStyle, { fontSize: `${fontSize}px` }]"
  >
    <div class="absolute inset-x-3 top-0 h-px bg-gradient-to-r from-transparent via-white/35 to-transparent" aria-hidden="true"></div>
    <span :class="['w-[0.45em] h-[0.45em] rounded-full bg-emerald-400 shrink-0', !reduced && 'animate-pulse']"></span>
    <span :key="`${animKey}-${motion}`" :class="['font-mono font-medium text-[1.15em] text-white tabular-nums', !reduced && 't-digit-group is-animating']">
      <span class="t-digit">+18</span><span class="t-digit" data-stagger="1">{{ decimal }}</span
      ><span class="t-digit" data-stagger="2">40</span>
      <span class="text-[0.72em] text-[#a1a1aa] ml-0.5">div</span>
    </span>
    <span class="font-mono text-[0.9em] text-[#d4d4d8] tabular-nums">04:12</span>
    <span class="font-mono text-[0.9em] text-emerald-300 tabular-nums">{{ fixed(24.5, 1) }}<span class="text-[#a1a1aa]">/h</span></span>
    <span class="w-px h-[0.9em] bg-white/15" aria-hidden="true"></span>
    <span class="text-[0.75em] text-[#d4d4d8]">Delirium</span>
  </div>

  <!-- Modos Estendido e Compacto: fiéis ao OverlayPreviewCard.vue -->
  <div
    v-else
    ref="card"
    :class="['relative rounded-xl ring-1 ring-white/15 shadow-xl overflow-hidden select-none', !reduced && 't-resize', outlineClass]"
    :style="[backgroundStyle, { fontSize: `${fontSize}px`, width: mode === 'extended' ? '25em' : '22em' }]"
  >
    <div class="flex items-center justify-between px-[0.75em] py-[0.42em] border-b border-white/[0.08]">
      <div class="flex items-center gap-[0.55em] min-w-0">
        <BrandLogo size="xs" />
        <span class="flex items-center gap-[0.35em] text-[0.74em] text-[#d4d4d8] truncate">
          <span :class="['w-[0.42em] h-[0.42em] rounded-full bg-emerald-400 shrink-0', !reduced && 'animate-pulse']"></span>
          <span>{{ t('settings.overlayPreview.map') }}</span>
        </span>
      </div>
      <span class="font-mono text-[0.72em] text-[#a1a1aa] tabular-nums">04:12</span>
    </div>

    <div class="px-[0.75em] py-[0.55em]">
      <div class="flex items-center justify-between gap-2 text-[0.75em] text-[#a1a1aa]">
        <span class="truncate">Sandspit · T15</span>
        <span class="font-mono text-[#d4d4d8] shrink-0">Delirium</span>
      </div>

      <div class="mt-[0.2em] flex items-baseline gap-[0.4em]">
        <span
          :key="`${animKey}-${motion}`"
          :class="['font-mono font-medium text-[1.45em] leading-none text-white tabular-nums', !reduced && 't-digit-group is-animating']"
        >
          <span class="t-digit">+18</span><span class="t-digit" data-stagger="1">{{ decimal }}</span
          ><span class="t-digit" data-stagger="2">40</span>
        </span>
        <span class="font-mono text-[0.78em] text-[#a1a1aa]">div</span>
        <span class="ml-auto font-mono text-[0.82em] text-emerald-300 tabular-nums">{{ fixed(24.5, 1) }} div/h</span>
      </div>

      <div v-if="mode === 'extended'" class="mt-[0.35em] flex items-center justify-between text-[0.72em] text-[#a1a1aa] font-mono tabular-nums">
        <span>{{ t('settings.overlayPreview.sessionDivH') }}</span>
        <span>{{ t('settings.overlayPreview.maps') }}</span>
      </div>
    </div>

    <div v-if="mode === 'extended'" class="border-t border-white/[0.08] px-[0.75em] py-[0.45em] space-y-[0.22em]">
      <div v-for="item in SAMPLE_LOOT" :key="item.name" class="flex items-center justify-between gap-2 text-[0.75em]">
        <span class="text-[#e4e4e7] truncate">
          {{ item.name }} <span class="text-[#71717a] font-mono">×{{ item.qty }}</span>
        </span>
        <span class="font-mono text-[#f4f4f5] tabular-nums shrink-0">{{ signed(item.val) }}</span>
      </div>
    </div>
  </div>
</template>
