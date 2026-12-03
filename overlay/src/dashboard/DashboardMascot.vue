<script setup>
// Breu na dashboard: canto inferior direito, discreto.
// Clicar nele dá um miado. Durante o guia da primeira sessão, quem aparece é o Breu do guia.
import { computed } from 'vue';
import Mascot from '../components/Mascot.vue';
import { bindMascotSound, createSoundPlayer } from '../mascot-sound.js';
import { useSettings } from '../settings.js';

const props = defineProps({
  location: { type: String, default: 'unknown' },
});

const settings = useSettings();
const sound = createSoundPlayer(
  () => ({
    enabled: settings.value.mascotSound,
    mascot: settings.value.showMascot,
    location: props.location,
    dashboard: true,
    windowHidden: document.hidden || !document.hasFocus(),
  }),
  () => settings.value.mascotVolume,
);
bindMascotSound(sound, settings);
const visible = computed(() => settings.value.showMascot && settings.value.guide !== 'running');
</script>

<template>
  <button
    v-if="visible"
    type="button"
    class="absolute right-3 bottom-3 z-30 rounded-lg p-1 opacity-90 hover:opacity-100 hover:bg-white/[0.04] focus-visible:outline focus-visible:outline-2 focus-visible:outline-gold"
    title="Breu"
    aria-label="Breu, o mascote (clique para um miado)"
    @click="sound.play('meow')"
  >
    <Mascot pose="idle" />
  </button>
</template>
