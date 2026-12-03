<script setup>
// Breu, o gatinho das dicas: pixel art 24x24 animada pelos quadros em src/assets/mascot/.
// O texto fica no MascotTip.
// Quem decide o quadro é o mascot-player.js (repouso, laço do estado, micro, ociosos, reações,
// transições e eventos); aqui só ligamos as props nele e pintamos o sprite. Não há animação em
// CSS: entre um quadro e outro a página fica parada de verdade.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { MASCOT_POSES } from '../mascot.js';
import { injectReducedMotion } from '../effects.js';
import { useSettings } from '../settings.js';
import { BLINK_STAGES, FRAME_COUNT, frameName } from '../mascot-gestures.js';
import { createMascotPlayer } from '../mascot-player.js';

// Um evento montado junto com o componente (o Breu muda de lugar ao falar) ainda toca.
const CUE_FRESH_MS = 1_500;

const props = defineProps({
  pose: { type: String, default: 'idle' },
  // Só escala inteira (24 px × escala): 2 = 48 px no overlay, 3 = 72 px em destaque.
  scale: { type: Number, default: 2 },
  // Gesto pedido: { gesture, key, at } (evento da fala, reação ou guia).
  cue: { type: Object, default: null },
  // Balão na tela: sem micro nem gesto ocioso.
  talking: Boolean,
  // Jogador no mapa: só a pose parada do estado. Nada de laço, gesto ou transição; ele pisca.
  calm: Boolean,
  // Quadro parado no lugar do laço do estado (ex.: `ok` no último passo do guia).
  still: { type: String, default: null },
});
const state = computed(() => (MASCOT_POSES.includes(props.pose) ? props.pose : 'idle'));
// Movimento reduzido: preferência do sistema ou a chave "Movimento: Reduzido". O overlay
// fornece as duas pelo App.vue; a dashboard não fornece, então a chave também é lida daqui.
const injected = injectReducedMotion();
const settings = useSettings();
const reducedMotion = computed(() => injected.value || settings.value.motion === 'reduced');

// Pixel nítido em qualquer DPI (125%, 150%): cada pixel da arte vira um número inteiro de
// pixels da tela. Em 125% e escala 2, 48 px CSS seriam 2,5 pixels de tela por pixel da arte;
// arredondamos para 3 e o tamanho em CSS fica 72 / 1,25 = 57,6 px.
const dpr = ref(typeof window !== 'undefined' ? window.devicePixelRatio || 1 : 1);
const size = computed(() => {
  const devicePixels = Math.max(1, Math.round(Math.max(1, Math.round(props.scale)) * dpr.value));
  return `${(24 * devicePixels) / dpr.value}px`;
});
const onResize = () => (dpr.value = window.devicePixelRatio || 1);

// ---- Tocador ----
const frame = ref(0);
const blink = ref(0); // estágio das pálpebras (0 = olho aberto)
const playing = ref(null); // nome do gesto tocando
const player = createMascotPlayer({
  onFrame(index) {
    frame.value = index;
    playing.value = player.state().playing;
  },
  onBlink: (stage) => (blink.value = stage),
});

// Janela escondida (dashboard minimizada): sem laço e sem agenda até voltar.
const hidden = ref(typeof document !== 'undefined' && document.hidden);
const onVisibility = () => (hidden.value = document.hidden);
const flags = computed(() => ({ calm: props.calm, talking: props.talking, reduced: reducedMotion.value, hidden: hidden.value, still: props.still }));
watch(flags, (value) => player.setFlags(value));
// Troca de pose (dormir, acordar) e gesto novo (fala, reação, guia).
watch(
  () => [state.value, props.cue?.key],
  ([pose, key], [, prevKey]) => player.update(pose, key && key !== prevKey ? props.cue?.gesture : null),
);

onMounted(() => {
  window.addEventListener('resize', onResize);
  document.addEventListener('visibilitychange', onVisibility);
  const fresh = props.cue?.gesture && Date.now() - (props.cue.at || 0) < CUE_FRESH_MS;
  player.start(state.value, flags.value, fresh ? props.cue.gesture : null);
});
onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize);
  document.removeEventListener('visibilitychange', onVisibility);
  player.stop();
});

// A pré-visualização toca qualquer gesto direto.
defineExpose({ play: (name) => player.play(name) });

const style = computed(() => ({
  '--mascot-size': size.value,
  '--mascot-frames': FRAME_COUNT,
  '--mascot-frame': frame.value,
  '--mascot-blink-stages': BLINK_STAGES,
  '--mascot-blink': Math.max(0, blink.value - 1),
}));
</script>

<template>
  <span
    :class="['mascot shrink-0', blink > 0 && 'is-blinking', playing && 'is-gesturing', calm && 'is-calm']"
    :data-state="state"
    :data-gesture="playing || undefined"
    :data-frame="frameName(frame)"
    :style="style"
    aria-hidden="true"
  ></span>
</template>

<!-- Um quadro do sprite por vez, por background-position; nada de keyframes. -->
<style scoped>
.mascot {
  --mascot-size: 48px; /* o componente troca pelo tamanho nítido no DPI atual */
  --mascot-frame: 0;
  position: relative;
  display: inline-block;
  width: var(--mascot-size);
  height: var(--mascot-size);
  background: url('../assets/mascot/sprite.png') no-repeat;
  background-size: calc(var(--mascot-size) * var(--mascot-frames)) var(--mascot-size);
  background-position: calc(var(--mascot-size) * -1 * var(--mascot-frame)) 0;
  image-rendering: pixelated;
}
/* Piscar: as pálpebras (três estágios lado a lado) por cima do quadro, sem parar a cauda. */
.mascot.is-blinking::after {
  content: '';
  position: absolute;
  inset: 0;
  background: url('../assets/mascot/blink-eyes.png') no-repeat;
  background-size: calc(var(--mascot-size) * var(--mascot-blink-stages)) var(--mascot-size);
  background-position: calc(var(--mascot-size) * -1 * var(--mascot-blink)) 0;
  image-rendering: pixelated;
}
</style>
