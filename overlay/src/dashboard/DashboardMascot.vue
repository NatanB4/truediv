<script setup>
import { t } from '../i18n/index.js';

// Breu in the dashboard: unobtrusive in the lower-right corner.
// Clicking him plays a meow. During the first-session guide, the guide's Breu is the one shown.
import { computed } from 'vue';
import Mascot from '../components/Mascot.vue';
import { bindMascotSound, createSoundPlayer } from '../mascot-sound.js';
import { mascotVisible } from '../mascot-visibility.js';
import { useSettings } from '../settings.js';

const props = defineProps({
  location: { type: String, default: 'unknown' },
  sessionId: { type: Number, default: null },
});

const settings = useSettings();
const visible = computed(() => mascotVisible(settings.value, props.sessionId) && settings.value.guide !== 'running');
const sound = createSoundPlayer(
  () => ({
    enabled: settings.value.mascotSound,
    mascot: visible.value,
    location: props.location,
    dashboard: true,
    windowHidden: document.hidden || !document.hasFocus(),
  }),
  () => settings.value.mascotVolume,
);
bindMascotSound(sound, settings, () => visible.value);
</script>

<template>
  <button
    v-if="visible"
    type="button"
    class="absolute right-3 bottom-3 z-30 rounded-lg p-1 opacity-90 hover:opacity-100 hover:bg-white/[0.04] focus-visible:outline focus-visible:outline-2 focus-visible:outline-gold"
    title="Breu"
    :aria-label="t('dashboard.mascot.meowButton')"
    @click="sound.play('meow')"
  >
    <Mascot pose="idle" />
  </button>
</template>
