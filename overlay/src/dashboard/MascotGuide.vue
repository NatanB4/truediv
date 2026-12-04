<script setup>
import { t } from '../i18n/index.js';

// First-session guide (docs/mascote-guia.md): Breu points out dashboard elements
// (`data-guide`). It is non-modal: the rest of the screen stays visible and clickable, focus moves to the
// guide once on opening and is never trapped. "Next" (or Enter on the button) advances. "Skip" or Esc
// ends the guide. It pauses in a map and resumes in the Hideout.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import Mascot from '../components/Mascot.vue';
import { GUIDE_LENGTH, guideCanRun, guideLine, guideNext, guideNextLabel, guideTarget } from '../mascot-guide.js';
import { bindMascotSound, createSoundPlayer } from '../mascot-sound.js';
import { GUIDE_STEPS, MASCOT_NAME } from '../mascot-texts.js';
import { mascotVisible } from '../mascot-visibility.js';
import { useSettings } from '../settings.js';

const props = defineProps({
  location: { type: String, default: 'unknown' },
  sessionId: { type: Number, default: null },
});

const settings = useSettings();
const step = ref(0);
const line = ref(0);
const rect = ref(null);
const next = ref(null);
const cue = ref(null);
const running = computed(() => settings.value.guide === 'running');
const visible = computed(() => running.value && mascotVisible(settings.value, props.sessionId));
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

const entry = computed(() => GUIDE_STEPS[step.value]);
const target = computed(() =>
  running.value ? guideTarget(step.value, line.value, (name) => Boolean(document.querySelector(`[data-guide="${name}"]`))) : null,
);
let seq = 0;
const playCue = (gesture) => (cue.value = { gesture, key: `guide:${gesture}:${(seq += 1)}`, at: Date.now() });

// Opens (or resumes) when it can and pauses in a map.
function sync() {
  const { guide } = settings.value;
  const canRun = guideCanRun({ guide, location: props.location, sessionId: props.sessionId });
  if (guide === 'running' && !canRun) settings.value.guide = 'paused';
  else if (guide !== 'running' && canRun) begin();
}

function begin() {
  settings.value.guideSessionId ??= props.sessionId;
  if (settings.value.guide === 'new') settings.value.guideStep = 0;
  step.value = Math.min(settings.value.guideStep, GUIDE_LENGTH - 1);
  line.value = 0;
  settings.value.guide = 'running';
  enterStep(true);
}

async function enterStep(focus = false) {
  cue.value = null;
  if (visible.value && entry.value.gesture) playCue(entry.value.gesture);
  if (visible.value && entry.value.sound) sound.play(entry.value.sound);
  await nextTick();
  measure();
  if (focus) next.value?.focus({ preventScroll: true });
}

function advance() {
  const position = guideNext(step.value, line.value);
  if (!position) return finish();
  const changedStep = position[0] !== step.value;
  [step.value, line.value] = position;
  settings.value.guideStep = step.value;
  if (changedStep) enterStep();
  else nextTick(measure);
}

function finish() {
  settings.value.guide = 'done';
  settings.value.guideStep = 0;
}

// Highlight: gold outline around the target (fixed on screen, does not intercept clicks).
function measure() {
  const el = target.value && document.querySelector(`[data-guide="${target.value}"]`);
  if (!el) {
    rect.value = null;
    return;
  }
  el.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  const box = el.getBoundingClientRect();
  rect.value = { left: box.left, top: box.top, width: box.width, height: box.height };
}

// Bubble below the target (or above if there is no room), kept inside the window. Centered with no target.
const BUBBLE_W = 340;
const bubbleStyle = computed(() => {
  const box = rect.value;
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  if (!box) return { left: `${Math.round((vw - BUBBLE_W) / 2)}px`, top: '72px' };
  const left = Math.min(Math.max(12, box.left), vw - BUBBLE_W - 12);
  const below = box.top + box.height + 12;
  return below + 140 < vh ? { left: `${left}px`, top: `${below}px` } : { left: `${left}px`, bottom: `${Math.max(12, vh - box.top + 12)}px` };
});

function onKey(event) {
  if (!running.value || event.key !== 'Escape') return;
  // Esc belongs to the guide except when another (modal) dialog is open.
  if (document.querySelector('[aria-modal="true"]')) return;
  event.preventDefault();
  finish();
}
const onLayout = () => running.value && measure();
const onLeave = () => {
  if (running.value) settings.value.guide = 'paused';
};

watch([() => settings.value.guide, () => props.location, () => props.sessionId], sync);
watch(visible, (shown) => {
  if (!shown) cue.value = null;
});
watch(target, () => nextTick(measure));
onMounted(() => {
  // Window reopened mid-guide: resume where it left off.
  if (settings.value.guide === 'running') settings.value.guide = 'paused';
  sync();
  window.addEventListener('keydown', onKey);
  window.addEventListener('resize', onLayout);
  window.addEventListener('scroll', onLayout, true);
  window.addEventListener('beforeunload', onLeave);
});
onBeforeUnmount(() => {
  onLeave();
  window.removeEventListener('keydown', onKey);
  window.removeEventListener('resize', onLayout);
  window.removeEventListener('scroll', onLayout, true);
  window.removeEventListener('beforeunload', onLeave);
});
</script>

<template>
  <template v-if="running">
    <div
      v-if="rect"
      class="guide-ring fixed z-40 pointer-events-none rounded-lg ring-2 ring-gold shadow-[0_0_0_4px_rgba(232,183,90,0.18)]"
      :style="{ left: `${rect.left - 4}px`, top: `${rect.top - 4}px`, width: `${rect.width + 8}px`, height: `${rect.height + 8}px` }"
      aria-hidden="true"
    ></div>
    <div
      class="guide-bubble fixed z-50 flex items-start gap-2 rounded-xl bg-ink/95 p-3 ring-1 ring-gold/40 shadow-2xl text-slate-200"
      :style="[bubbleStyle, { width: `${BUBBLE_W}px` }]"
      role="dialog"
      aria-modal="false"
      aria-labelledby="guide-title"
      aria-describedby="guide-text"
    >
      <Mascot v-if="visible" :pose="entry.pose" :still="entry.still" :cue="cue" talking />
      <div class="flex-1 min-w-0 flex flex-col gap-2">
        <div id="guide-title" class="text-[11px] text-slate-300">
          {{
            t('dashboard.mascot.guideProgress', { name: visible ? MASCOT_NAME : t('settings.mascot.firstSessionGuide'), step: step + 1, total: GUIDE_LENGTH })
          }}
        </div>
        <p id="guide-text" class="m-0 text-[13px] leading-snug text-slate-100" aria-live="polite">{{ guideLine(settings, sessionId, step, line) }}</p>
        <div class="flex items-center justify-end gap-2 pt-1">
          <button type="button" class="h-7 px-3 rounded-md text-[12px] text-slate-300 hover:text-white hover:bg-white/10" @click="finish">
            {{ t('dashboard.mascot.skipGuide') }}
          </button>
          <button
            ref="next"
            type="button"
            class="h-7 px-3 rounded-md text-[12px] font-medium bg-gold/20 text-gold hover:bg-gold/30 focus-visible:outline focus-visible:outline-2 focus-visible:outline-gold"
            @click="advance"
          >
            {{ guideNextLabel(step, line) }}
          </button>
        </div>
      </div>
    </div>
  </template>
</template>

<style scoped>
.guide-ring {
  transition:
    left 180ms ease-out,
    top 180ms ease-out,
    width 180ms ease-out,
    height 180ms ease-out;
}
@media (prefers-reduced-motion: reduce) {
  .guide-ring {
    transition: none;
  }
}
</style>
