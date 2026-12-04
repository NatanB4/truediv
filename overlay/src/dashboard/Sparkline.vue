<script setup>
import { t } from '../i18n/index.js';

import { computed, ref } from 'vue';
import { writable, fixed } from '../format.js';

// Thin line with a soft area fill and a tooltip at the point nearest the mouse.
const props = defineProps({
  points: { type: Array, default: () => [] }, // [{ value, label }]
  color: { type: String, default: '#e8b75a' },
  format: { type: Function, default: (v) => fixed(v, 2) },
  // Height in px (the internal SVG scale does not change).
  height: { type: Number, default: 48 },
  // 1 px line at zero.
  zero: Boolean,
  // Cumulative curve: starts at 0 (before the first point) and shows the initial and current values at the ends.
  // `endLabel` formats the end labels (short, no unit).
  endLabel: { type: Function, default: null },
});
const W = 300;
const H = 48;
const hover = ref(null);

// A point that cannot be drawn (non-finite) is left out of the curve.
const points = computed(() => props.points.filter((p) => writable(p.value)));
const series = computed(() => (props.endLabel && points.value.length ? [{ value: 0, label: t('dashboard.sparkline.home') }, ...points.value] : points.value));
const bounds = computed(() => {
  const values = series.value.map((p) => p.value);
  const min = Math.min(0, ...values);
  return { min, max: Math.max(...values, min + 1e-9) };
});
const zeroY = computed(() => H - 4 - ((0 - bounds.value.min) / (bounds.value.max - bounds.value.min)) * (H - 8));
const coords = computed(() => {
  const values = series.value.map((p) => p.value);
  if (values.length < 2) return [];
  const { min, max } = bounds.value;
  return series.value.map((p, i) => ({
    x: (i / (values.length - 1)) * W,
    y: H - 4 - ((p.value - min) / (max - min)) * (H - 8),
    ...p,
  }));
});
const line = computed(() => coords.value.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(' '));
const area = computed(() => (coords.value.length ? `0,${H} ${line.value} ${W},${H}` : ''));

function onMove(event) {
  const box = event.currentTarget.getBoundingClientRect();
  const x = ((event.clientX - box.left) / box.width) * W;
  hover.value = coords.value.reduce((best, c) => (!best || Math.abs(c.x - x) < Math.abs(best.x - x) ? c : best), null);
}
</script>

<template>
  <div class="flex items-end gap-2" :style="{ height: `${height}px` }">
    <span v-if="endLabel && coords.length" class="shrink-0 font-mono text-[11px] leading-none text-slate-300 tabular-nums" aria-hidden="true">{{
      endLabel(coords[0].value)
    }}</span>
    <div class="relative flex-1 min-w-0 h-full" @mousemove="onMove" @mouseleave="hover = null">
      <svg v-if="coords.length" :viewBox="`0 0 ${W} ${H}`" preserveAspectRatio="none" class="w-full h-full overflow-visible">
        <line v-if="zero" x1="0" :x2="W" :y1="zeroY" :y2="zeroY" stroke="rgba(255,255,255,0.15)" vector-effect="non-scaling-stroke" />
        <polygon :points="area" :fill="color" fill-opacity="0.08" />
        <polyline :points="line" fill="none" :stroke="color" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linejoin="round" />
        <template v-if="hover">
          <line :x1="hover.x" :x2="hover.x" y1="0" :y2="H" stroke="rgba(255,255,255,0.2)" vector-effect="non-scaling-stroke" />
          <circle :cx="hover.x" :cy="hover.y" r="4" :fill="color" stroke="#11161f" stroke-width="2" vector-effect="non-scaling-stroke" />
        </template>
      </svg>
      <div v-else class="h-full flex items-end text-[11px] text-slate-300">{{ t('dashboard.sparkline.enoughData') }}</div>
      <div
        v-if="hover"
        class="pointer-events-none absolute -top-8 z-10 px-2 py-1 rounded bg-black/90 ring-1 ring-white/10 text-[11px] whitespace-nowrap"
        :style="{ left: `${(hover.x / W) * 100}%`, transform: 'translateX(-50%)' }"
      >
        <span class="text-slate-300">{{ hover.label }}</span>
        <span class="ml-2 font-mono text-slate-100">{{ format(hover.value) }}</span>
      </div>
    </div>
    <span v-if="endLabel && coords.length" class="shrink-0 font-mono text-[11px] leading-none text-slate-300 tabular-nums" aria-hidden="true">{{
      endLabel(coords.at(-1).value)
    }}</span>
  </div>
</template>
