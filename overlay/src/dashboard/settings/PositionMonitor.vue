<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import OverlayPreview from './OverlayPreview.vue';
import { CORNERS, findCorner } from './corners.js';
import { playUiSound } from '../../uiSounds.js';

const props = defineProps({
  previewCorner: { type: String, default: 'top-right' },
  mode: { type: String, default: 'extended' },
  theme: { type: String, default: 'original' },
  opacity: { type: Number, default: 0.92 },
  fontScale: { type: Number, default: 1 },
  motion: { type: String, default: 'full' },
  animKey: { type: Number, default: 0 },
  overlayNatural: { type: Object, default: () => ({ w: 325, h: 190 }) },
});

const emit = defineEmits(['place']);

const GAME_WIDTH = 1920;
const monitorFrame = ref(null);
const monitorWidth = ref(290);
let observer = null;

watch(monitorFrame, (el) => {
  observer?.disconnect();
  if (!el) return;
  monitorWidth.value = el.getBoundingClientRect().width || 290;
  observer = new ResizeObserver(([entry]) => {
    if (entry.contentRect.width > 0) monitorWidth.value = entry.contentRect.width;
  });
  observer.observe(el);
});

onBeforeUnmount(() => observer?.disconnect());

const monitorScale = computed(() => Math.max(0.1, monitorWidth.value / GAME_WIDTH));
const dashedTargetStyle = computed(() => ({
  width: `${Math.max(18, Math.round(props.overlayNatural.w * monitorScale.value))}px`,
  height: `${Math.max(10, Math.round(props.overlayNatural.h * monitorScale.value))}px`,
}));
const activeCorner = computed(() => findCorner(props.previewCorner));
</script>

<template>
  <div
    ref="monitorFrame"
    class="settings-preview-host relative w-full rounded-xl overflow-hidden bg-[#09090b] ring-1 ring-white/[0.08] shadow-[inset_0_1px_4px_rgba(0,0,0,0.7)]"
    style="aspect-ratio: 1920 / 1080"
  >
    <div class="absolute inset-0 bg-black/25" aria-hidden="true"></div>

    <button
      v-for="c in CORNERS"
      :key="c.id"
      type="button"
      :title="c.label"
      :aria-label="c.label"
      :style="dashedTargetStyle"
      :class="[
        'absolute z-10 rounded-md border border-dashed',
        motion === 'full' ? 'transition-all duration-150' : '',
        c.pos,
        // O canto da prévia fica sem desenho (a miniatura já está nele), mas aceita clique: a posição real do overlay não é conhecida.
        previewCorner === c.id ? 'border-transparent' : 'border-white/40 bg-[#09090b]/55 hover:bg-white/15 hover:border-white/80',
      ]"
      @click="
        emit('place', c.id);
        playUiSound('click');
      "
    ></button>

    <div :class="['absolute z-20 pointer-events-none', activeCorner.pos]">
      <div
        :key="motion === 'full' ? previewCorner : 'static'"
        :class="motion === 'full' ? 't-panel-enter-active' : ''"
        :style="{ transform: `scale(${monitorScale})`, transformOrigin: activeCorner.origin }"
      >
        <OverlayPreview :mode="mode" :theme="theme" :opacity="opacity" :font-scale="fontScale" :motion="motion" :anim-key="animKey" />
      </div>
    </div>
  </div>
</template>
