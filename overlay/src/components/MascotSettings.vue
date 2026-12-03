<script setup>
// Bloco "Mascote" das configurações visuais do overlay: mostrar, sons e volume (preferência de
// experiência). O limiar do inventário e o guia ficam na dashboard.
import { computed } from 'vue';
import { pill } from '../dashboard/ui.js';
import { LABELS } from './overlayOptions.js';

const settings = defineModel({ type: Object, required: true });
const mutedCount = computed(() => Object.values(settings.value.mascotMuted || {}).filter(Boolean).length);
const OPTIONS = [
  [true, 'Mostrar'],
  [false, 'Esconder'],
];
const SOUND_OPTIONS = [
  [true, 'Ligados'],
  [false, 'Desligados'],
];
</script>

<template>
  <div class="flex flex-col gap-1">
    <span id="mascot-label" class="text-[12px] font-medium text-slate-300">Mascote (Breu)</span>
    <div class="flex gap-2" role="group" aria-labelledby="mascot-label">
      <button
        v-for="[value, label] in OPTIONS"
        :key="label"
        :class="pill(settings.showMascot === value)"
        :aria-pressed="settings.showMascot === value"
        @click="settings.showMascot = value"
      >
        {{ label }}
      </button>
    </div>
    <span class="text-[12px] text-slate-300">O gatinho dá as dicas e os avisos. Escondido, os avisos continuam em texto.</span>
    <button v-if="mutedCount" :class="[pill(false), 'self-start']" @click="settings.mascotMuted = {}">Reativar dicas escondidas ({{ mutedCount }})</button>
    <button v-if="settings.mascotSilencedSession != null" :class="[pill(false), 'self-start']" @click="settings.mascotSilencedSession = null">
      Reativar o Breu nesta sessão
    </button>
  </div>
  <div v-if="settings.showMascot" class="flex flex-col gap-1">
    <span id="mascot-sound-label" class="text-[12px] font-medium text-slate-300">{{ LABELS.sound }}</span>
    <div class="flex gap-2" role="group" aria-labelledby="mascot-sound-label">
      <button
        v-for="[value, label] in SOUND_OPTIONS"
        :key="label"
        :class="pill(settings.mascotSound === value)"
        :aria-pressed="settings.mascotSound === value"
        @click="settings.mascotSound = value"
      >
        {{ label }}
      </button>
    </div>
    <label v-if="settings.mascotSound" class="flex flex-col gap-1">
      <span class="text-[12px] font-medium text-slate-300">{{ LABELS.volume }} {{ Math.round(settings.mascotVolume * 100) }}%</span>
      <input v-model.number="settings.mascotVolume" class="accent-gold" type="range" min="0" max="1" step="0.05" />
    </label>
    <span class="text-[12px] text-slate-300">{{ LABELS.soundHelp }}</span>
  </div>
</template>

<style scoped>
.accent-gold {
  accent-color: var(--color-gold, #ffffff);
}
</style>
