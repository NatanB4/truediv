<script setup>
// Breu, the tip kitten: 24x24 pixel art animated by the frames in src/assets/mascot/.
// The text lives in MascotTip.
// mascot-player.js picks the frame (rest, state loop, micro gestures, idle gestures, reactions,
// transitions, and events). Here we only wire up the props and draw the sprite. There is no CSS
// animation: the page stays completely still between frames.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { MASCOT_POSES } from '../mascot.js';
import { injectReducedMotion } from '../effects.js';
import { useSettings } from '../settings.js';
import { BLINK_STAGES, FRAME_COUNT, frameName } from '../mascot-gestures.js';
import { createMascotPlayer } from '../mascot-player.js';

// An event mounted along with the component (Breu moves when speaking) still plays.
const CUE_FRESH_MS = 1_500;

const props = defineProps({
  pose: { type: String, default: 'idle' },
  // Integer scaling only (24 px × scale): 2 = 48 px in the overlay, 3 = 72 px when featured.
  scale: { type: Number, default: 2 },
  // Requested gesture: { gesture, key, at } (speech, reaction, or guide event).
  cue: { type: Object, default: null },
  // Speech bubble on screen: no micro or idle gestures.
  talking: Boolean,
  // Player in a map: only the still pose for the state. No loop, gesture, or transition. He blinks.
  calm: Boolean,
  // Still frame in place of the state loop (e.g. `ok` on the last guide step).
  still: { type: String, default: null },
});
const state = computed(() => (MASCOT_POSES.includes(props.pose) ? props.pose : 'idle'));
// Reduced motion: system preference or the "Motion: Reduced" toggle. The overlay
// provides both via App.vue. The dashboard does not, so the toggle is also read here.
const injected = injectReducedMotion();
const settings = useSettings();
const reducedMotion = computed(() => injected.value || settings.value.motion === 'reduced');

// Sharp pixels at any DPI (125%, 150%): each art pixel becomes a whole number of
// screen pixels. At 125% and scale 2, 48 CSS px would be 2.5 screen pixels per art pixel;
// we round to 3 and the CSS size becomes 72 / 1.25 = 57.6 px.
const dpr = ref(typeof window !== 'undefined' ? window.devicePixelRatio || 1 : 1);
const size = computed(() => {
  const devicePixels = Math.max(1, Math.round(Math.max(1, Math.round(props.scale)) * dpr.value));
  return `${(24 * devicePixels) / dpr.value}px`;
});
const onResize = () => (dpr.value = window.devicePixelRatio || 1);

// ---- Player ----
const frame = ref(0);
const blink = ref(0); // Eyelid stage (0 = eye open)
const playing = ref(null); // Name of the gesture playing
const player = createMascotPlayer({
  onFrame(index) {
    frame.value = index;
    playing.value = player.state().playing;
  },
  onBlink: (stage) => (blink.value = stage),
});

// Hidden window (dashboard minimized): no loop or scheduling until it comes back.
const hidden = ref(typeof document !== 'undefined' && document.hidden);
const onVisibility = () => (hidden.value = document.hidden);
const flags = computed(() => ({ calm: props.calm, talking: props.talking, reduced: reducedMotion.value, hidden: hidden.value, still: props.still }));
watch(flags, (value) => player.setFlags(value));
// Pose change (sleep, wake) and new gesture (speech, reaction, guide).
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

// The preview plays any gesture directly.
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

<!-- One sprite frame at a time via background-position. No keyframes. -->
<style scoped>
.mascot {
  --mascot-size: 48px; /* The component switches to the size that stays sharp at the current DPI. */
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
/* Blinking: eyelids (three stages side by side) over the frame without stopping the tail. */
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
