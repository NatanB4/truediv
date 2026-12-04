<script setup>
import { t } from '../i18n/index.js';

// "Mascot" section of the overlay appearance settings: visibility, sounds, and volume (experience
// preferences). The inventory threshold and guide are in the dashboard.
import { computed } from 'vue';
import { pill } from '../dashboard/ui.js';
import { mascotStatus } from '../mascot-visibility.js';
import MascotModeControl from './MascotModeControl.vue';
import { LABELS } from './overlayOptions.js';

const settings = defineModel({ type: Object, required: true });
const props = defineProps({ sessionId: { type: Number, default: null } });
const status = computed(() => mascotStatus(settings.value, props.sessionId));
const visible = computed(() => status.value === 'visible');
const mutedCount = computed(() => Object.values(settings.value.mascotMuted || {}).filter(Boolean).length);
const SOUND_OPTIONS = [
  [true, 'settings.mascot.soundsOn'],
  [false, 'settings.mascot.soundsOff'],
];
</script>

<template>
  <div class="flex flex-col gap-1">
    <MascotModeControl :settings="settings" :session-id="sessionId" :label="t('settings.mascot.title')" />
    <button v-if="mutedCount" :class="[pill(false), 'self-start']" @click="settings.mascotMuted = {}">
      {{ t('settings.mascot.restoreTips', { count: mutedCount }) }}
    </button>
    <button v-if="status === 'silenced'" :class="[pill(false), 'self-start']" @click="settings.mascotSilencedSession = null">
      {{ t('settings.mascot.unmuteSession') }}
    </button>
  </div>
  <div v-if="visible" class="flex flex-col gap-1">
    <span id="mascot-sound-label" class="text-[12px] font-medium text-slate-300">{{ LABELS.sound }}</span>
    <div class="flex gap-2" role="group" aria-labelledby="mascot-sound-label">
      <button
        v-for="[value, label] in SOUND_OPTIONS"
        :key="label"
        :class="pill(settings.mascotSound === value)"
        :aria-pressed="settings.mascotSound === value"
        @click="settings.mascotSound = value"
      >
        {{ t(label) }}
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
