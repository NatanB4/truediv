<script setup>
import { t } from './i18n/index.js';

import { computed, nextTick, onBeforeUnmount, onMounted, provide, reactive, ref, watch } from 'vue';
import { BASE_FONT_PX, OUTLINE_BELOW, useSettings } from './settings.js';
import { MODES, MODE_NAME } from './components/modes.js';
import LootList from './components/LootList.vue';
import LootRevelation from './components/LootRevelation.vue';
import CaptureStatus from './components/CaptureStatus.vue';
import Mascot from './components/Mascot.vue';
import MascotTip from './components/MascotTip.vue';
import MinimalBar from './components/MinimalBar.vue';
import OverlayHeader from './components/OverlayHeader.vue';
import OverlayStats from './components/OverlayStats.vue';
import PriceUpdateNotice from './components/PriceUpdateNotice.vue';
import SettingsPanel from './components/SettingsPanel.vue';
import { useMascot } from './useMascot.js';
import { useEngineHealth } from './useEngineHealth.js';
import { engineMessageText, trackingStatus } from './engineTexts.js';
import { useOverlayVisibility } from './useOverlayVisibility.js';
import { bindMascotSound, createSoundPlayer, soundForTip } from './mascot-sound.js';
import { mascotVisible } from './mascot-visibility.js';
import { trackGuideSession } from './mascot-guide.js';
import { captureAlert, inventoryAlmostFull } from './capture.js';
import { REDUCED_MOTION, useReducedMotion } from './effects.js';
import { duration } from './format.js';
import { useOverlayPointer } from './useOverlayPointer.js';
import './components/overlay-v12.css';

const api = window.truediv;
// The border is a 1 px shadow outside the root: the window has that padding around it (m-px), or the shadow gets clipped.
const EDGE_PX = 1;
const WINDOW_MIN_HEIGHT = 40; // electron/main.cjs, fit-size: a small font leaves extra window space beneath the minimal bar
const EMPTY_SESSION = {
  runs: 0,
  rate_divine: 0,
  rate_map_seconds: 0,
  coverage: null,
};

const settings = useSettings();
// Reduced motion (system setting or app toggle) for all overlay components.
const reducedMotion = useReducedMotion(settings);
provide(REDUCED_MOTION, reducedMotion);
// Windows high contrast (main process, nativeTheme): opaque black background and light text.
const highContrast = ref(false);

const state = reactive({
  location: 'unknown',
  current: null,
  session: EMPTY_SESSION,
  runs: [],
  divine_icon: null,
  message: '',
  alive: false,
  profiles: [],
  active_profile: null,
});
const mode = ref('extended');
const passthrough = ref(false);
const onBar = ref(false);
const header = ref(null);
const bar = ref(null);
const showSettings = ref(false);
const root = ref(null);
const revelation = ref(null);
const revelationKey = ref(0);
const profitReveal = ref(null);
const rateSnapshot = ref(null);
const celebratedMap = ref(null);
// Short header notice when switching modes and relevant engine error on one line.
const modeToast = ref('');
const warningEvent = ref(null);
const warning = computed(() => engineMessageText(warningEvent.value));
let toastTimer = null;
let warningTimer = null;
let observer = null;

// Map in focus in the overlay: the active map or last map of the session (including in the Hideout).
const shownRun = computed(() => state.current || state.runs?.[0] || null);
const strategy = computed(() => state.profiles.find((profile) => profile.id === state.active_profile) || null);
const celebrated = computed(() => celebratedMap.value !== null && celebratedMap.value === shownRun.value?.started_at);
// L16: a stopped, silent, or logless engine changes the status and marks the numbers as stale.
const engine = useEngineHealth(state);
const statusText = computed(() => trackingStatus(state, engine.problem.value));
const minimalBar = computed(() => mode.value === 'minimal' && !showSettings.value);
const {
  hovered,
  send: sendPointer,
  onMouseMove,
  leave: leavePointer,
} = useOverlayPointer(api, () => ({
  passthrough: passthrough.value,
  settingsOpen: showSettings.value,
  minimal: minimalBar.value,
  inMap: state.location === 'map',
  barBottom: bar.value?.barBottom() ?? header.value?.$el?.getBoundingClientRect().bottom ?? 0,
  windowBottom: root.value ? Math.max(WINDOW_MIN_HEIGHT, Math.ceil(root.value.scrollHeight + 2 * EDGE_PX)) : 0,
}));
// The same background (opacity and theme) applies in all three modes. In minimal mode it goes on the bar.
const background = computed(() => {
  const a = highContrast.value ? 1 : settings.value.opacity;
  if (highContrast.value) return { background: 'rgba(0,0,0,1)' };
  return settings.value.theme === 'black'
    ? { background: `rgba(9, 9, 11, ${a})` }
    : { background: `linear-gradient(180deg, rgba(17, 22, 32, ${a}), rgba(10, 13, 20, ${a}))` };
});
// Breu: the loot reveal takes priority over speech.
const overlayVisible = useOverlayVisibility(api);
// Speech waits until the loot reveal and the first-session guide have had their turns.
const sessionId = computed(() => state.session_info?.id ?? null);
const breuHere = computed(() => overlayVisible.value && mascotVisible(settings.value, sessionId.value) && settings.value.guide !== 'running');
const mascot = useMascot(
  () => state,
  settings,
  () => ({ mode: mode.value, busy: Boolean(revelation.value) || !breuHere.value }),
);
const breuVisible = computed(() => breuHere.value && Boolean(mascot.tip.value?.text) && !(minimalBar.value && revelation.value));
const mascotShows = (kind) => breuVisible.value && mascot.tip.value.kind === kind;
// Breu's sounds accompany his lines.
const sound = createSoundPlayer(
  () => ({ enabled: settings.value.mascotSound, mascot: breuVisible.value, location: state.location }),
  () => settings.value.mascotVolume,
);
bindMascotSound(sound, settings, () => breuVisible.value);
watch(
  () => mascot.tip.value?.key,
  () => sound.play(soundForTip(mascot.tip.value)),
);
const mascotProps = computed(() => ({ cue: mascot.cue.value, calm: state.location === 'map' }));
const inventoryWarning = computed(
  () => !mascotShows('inventory-full') && !settings.value.mascotMuted['inventory-full'] && inventoryAlmostFull(state, settings.value.freeCellsLimit),
);
const lootBaseReady = computed(
  () =>
    !mascotShows('loot-base') &&
    !settings.value.lootTipDismissed &&
    !state.runs.length &&
    state.alive &&
    state.location === 'hideout' &&
    state.baseline_read_at &&
    state.capture?.phase === 'base' &&
    !captureAlert(state.capture),
);

function revealLoot(result) {
  revelation.value = result;
  revelationKey.value += 1;
  profitReveal.value = { value: state.current?.profit_divine ?? 0, pulse: false };
  // Copy: Div/h is frozen at its previous value until the count-up ends.
  rateSnapshot.value = { run: state.current && { ...state.current }, session: { ...state.session } };
}

function settleProfit(pulse) {
  profitReveal.value = { ...profitReveal.value, value: revelation.value.profit_divine, pulse };
  // Jackpot speech accompanies the reveal. Loss speech only plays when switching maps (useMascot).
  if (pulse) mascot.reportMapResult(state.current?.started_at ?? revelationKey.value, 'jackpot');
  rateSnapshot.value = null;
  if (pulse) celebratedMap.value = state.current?.started_at ?? null;
}

function advanceProfit(value, duration) {
  profitReveal.value = { value, duration, pulse: false };
}

function clearRevelation() {
  revelation.value = null;
  profitReveal.value = null;
  rateSnapshot.value = null;
}

function showToast(text) {
  modeToast.value = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (modeToast.value = ''), 1200);
}

function togglePassthrough() {
  passthrough.value = !passthrough.value;
  if (mode.value !== 'minimal') {
    showToast(passthrough.value ? t('overlay.clickThrough') : t('overlay.clickThroughOff'));
  }
}
async function setMode(next) {
  if (!MODES.includes(next) || next === mode.value) return;
  mode.value = next;
  api.setMode(next);
  showToast(t('overlay.modes.changed', { value1: MODE_NAME[next].toLowerCase() }));
  await nextTick();
  fit();
}
const nextMode = () => setMode(MODES[(MODES.indexOf(mode.value) + 1) % MODES.length]);
function showWarning(event) {
  warningEvent.value = event;
  clearTimeout(warningTimer);
  warningTimer = setTimeout(() => (warningEvent.value = null), 10000);
}
function fit() {
  if (!root.value) return;
  if (showSettings.value) api.fitSize(Math.max(325, root.value.scrollWidth), 460);
  else api.fitSize(root.value.scrollWidth + 2 * EDGE_PX, root.value.scrollHeight + 2 * EDGE_PX);
}

onMounted(async () => {
  const saved = await api.getMode();
  mode.value = MODES.includes(saved) ? saved : 'extended';
  // Mode changed in the dashboard (Settings › Overlay): the main process has already resized the window.
  api.onHighContrast((on) => (highContrast.value = on));
  api.onOverlayMode((next) => {
    if (MODES.includes(next)) mode.value = next;
  });
  api.onEngine((message) => {
    engine.onMessage(message);
    if (message.type !== 'state') {
      if (message.type === 'loot_revelation') revealLoot(message);
      if (message.type === 'error') showWarning(message);
      return;
    }
    // A new session (or switching to another session) also clears the previous map's reveal.
    if (message.location !== 'hideout' || message.session_info?.id !== state.session_info?.id) clearRevelation();
    if (message.current?.started_at !== state.current?.started_at) celebratedMap.value = null;
    trackGuideSession(settings.value, message);
    Object.assign(state, message, { alive: true });
  });
  api.command('state');
  window.addEventListener('mousemove', onMouseMove);
  // Enter and leave events come from the main process: the drag bar misleads mousemove and mouseleave.
  api.onOverlayHover((inside) => (inside ? (hovered.value = true) : leavePointer()));
  api.onOverlayBar((value) => (onBar.value = value));
  sendPointer();
  observer = new ResizeObserver(() => {
    fit();
    sendPointer();
  });
  if (root.value) observer.observe(root.value);
});
onBeforeUnmount(() => {
  window.removeEventListener('mousemove', onMouseMove);
  observer?.disconnect();
  clearTimeout(toastTimer);
  clearTimeout(warningTimer);
  api.setPointer({ on: false });
});
watch(
  () => state.runs.length,
  (count) => {
    if (count > 0 && !settings.value.lootTipDismissed) settings.value.lootTipDismissed = true;
  },
);
watch(
  () => [mode.value, showSettings.value, settings.value.fontScale, breuVisible.value, mascot.tip.value?.key],
  () => nextTick(fit),
);
watch(
  () => [passthrough.value, mode.value, showSettings.value, settings.value.fontScale, state.location],
  () => nextTick(sendPointer),
);
</script>

<template>
  <div
    ref="root"
    :class="[
      'flex flex-col relative text-slate-200 select-none',
      !showSettings && 'm-px',
      minimalBar ? 'w-max' : [showSettings && 'w-full h-screen', 'overflow-hidden rounded-xl ring-1 ring-white/15 shadow-xl'],
      settings.opacity < OUTLINE_BELOW && !highContrast && 'text-outline',
      'ov ds12',
      reducedMotion && 'motion-reduced',
      highContrast && 'hc',
    ]"
    :style="[
      minimalBar ? {} : background,
      !minimalBar && !showSettings ? { width: mode === 'extended' ? '25em' : '22em' } : {},
      { fontSize: `${BASE_FONT_PX * settings.fontScale}px`, '--ov-scale': settings.fontScale },
    ]"
  >
    <MinimalBar
      v-if="minimalBar"
      ref="bar"
      :problem="engine.problem.value"
      :capture="state.capture"
      :run="shownRun"
      :location="state.location"
      :icon="state.divine_icon"
      :hovered="hovered"
      :passthrough="passthrough"
      :scale="settings.fontScale"
      :strategy="strategy"
      :profit-reveal="profitReveal"
      :rate-snapshot="rateSnapshot"
      :celebrated="celebrated"
      :background="background"
      @next-mode="nextMode"
      @dashboard="api.openDashboard()"
      @toggle-passthrough="togglePassthrough"
    />

    <PriceUpdateNotice
      v-if="minimalBar"
      :live="state"
      class="self-start w-0 min-w-full mt-1 px-[0.55em] py-[0.2em] text-center text-[0.75em] pointer-events-none"
    />
    <template v-if="minimalBar">
      <CaptureStatus v-if="inventoryWarning" inventory-full variant="compact" class="self-start w-0 min-w-full mt-1 text-[0.75em] pointer-events-none" />
      <CaptureStatus v-if="lootBaseReady" :capture="state.capture" variant="compact" class="self-start w-0 min-w-full mt-1 text-[0.75em] pointer-events-none" />
    </template>

    <template v-if="!minimalBar">
      <OverlayHeader
        ref="header"
        :hovered="hovered || showSettings"
        :passthrough="passthrough"
        :bar-hover="passthrough && onBar && !showSettings"
        :mode="mode"
        :location="state.location"
        :status-text="statusText"
        :icon="state.divine_icon"
        :time="shownRun ? duration(shownRun.seconds) : '–'"
        :toast="modeToast"
        :scale="settings.fontScale"
        @settings="showSettings = true"
        @next-mode="nextMode"
        @dashboard="api.openDashboard()"
        @toggle-passthrough="togglePassthrough"
        @hide="api.setOverlayVisible(false)"
      />
      <p
        v-if="engine.problem.value"
        role="status"
        class="mx-[0.75em] mt-[0.35em] px-[0.55em] py-[0.3em] rounded-md border border-amber-400/25 bg-[#18181c]/90 text-amber-200 text-[0.72em] leading-tight"
        :class="engine.problem.value.kind === 'db_wait' ? 'whitespace-normal' : 'truncate'"
        :title="engine.problem.value.detail"
      >
        {{ engine.problem.value.title }} · {{ engine.problem.value.kind === 'log' ? t('overlay.figuresPaused') : engine.problem.value.detail }}
      </p>
      <PriceUpdateNotice :live="state" class="mx-[0.75em] mt-[0.35em] px-[0.55em] py-[0.3em] text-[0.72em]" />
      <OverlayStats
        :class="engine.problem.value && 'opacity-40'"
        :capture="state.capture"
        :run="shownRun"
        :session="state.session"
        :icon="state.divine_icon"
        :strategy="strategy"
        :profit-reveal="profitReveal"
        :rate-snapshot="rateSnapshot"
        :celebrated="celebrated"
        :tip-dismissed="settings.lootTipDismissed || mascotShows('loot-base')"
        :extended="mode === 'extended'"
        :warning="warning"
        :first-session="!state.runs.length"
        @dismiss-tip="settings.lootTipDismissed = true"
      >
        <template #notices>
          <CaptureStatus v-if="inventoryWarning" inventory-full class="mx-3 mb-1.5 text-[0.72em] pointer-events-none" />
          <CaptureStatus v-if="lootBaseReady" :capture="state.capture" class="mx-3 mb-1.5 text-[0.72em] pointer-events-none" />
          <CaptureStatus
            v-if="!mascotShows('multi-entry') && shownRun?.entries > 1"
            :entries="shownRun.entries"
            class="mx-3 mb-1.5 text-[0.72em] pointer-events-none"
          />
        </template>
        <template #reveal>
          <LootRevelation
            v-if="revelation"
            :key="revelationKey"
            :result="revelation"
            @progress="advanceProfit"
            @settle="settleProfit"
            @done="clearRevelation"
          />
        </template>
      </OverlayStats>
      <!-- Breu's speech has its own line in the flow (extended and compact). -->
      <div v-if="breuVisible" class="flex items-start gap-1.5 px-2 pt-1.5 pb-1">
        <Mascot v-bind="mascotProps" :pose="mascot.pose.value" talking />
        <MascotTip
          class="flex-1 min-w-0 mt-1"
          :tip="mascot.tip.value"
          @close="mascot.close()"
          @mute="mascot.mute($event)"
          @silence="mascot.silence()"
          @hold="mascot.hold($event)"
        />
      </div>
      <LootList v-if="mode === 'extended'" :run="shownRun" />
    </template>

    <!-- In minimal mode the reveal goes right below the bar. -->
    <LootRevelation
      v-if="revelation && minimalBar"
      :key="revelationKey"
      :result="revelation"
      class="w-0 min-w-full mt-1 rounded-xl ring-1 ring-white/15 shadow-xl"
      @progress="advanceProfit"
      @settle="settleProfit"
      @done="clearRevelation"
    />

    <!-- In minimal mode speech goes below the bar, like the reveal (which takes priority). -->
    <div
      v-if="minimalBar && breuVisible"
      class="w-0 min-w-full mt-1.5 flex items-start gap-1.5 rounded-xl px-2 py-1.5 ring-1 ring-white/15 shadow-xl"
      :style="background"
    >
      <Mascot v-bind="mascotProps" :pose="mascot.pose.value" talking />
      <MascotTip
        class="flex-1 min-w-0 mt-1"
        :tip="mascot.tip.value"
        @close="mascot.close()"
        @mute="mascot.mute($event)"
        @silence="mascot.silence()"
        @hold="mascot.hold($event)"
      />
    </div>

    <SettingsPanel
      v-if="showSettings"
      v-model="settings"
      :session-id="sessionId"
      :mode="mode"
      @mode="setMode"
      @close="showSettings = false"
      @dashboard="api.openDashboard()"
      @corner="api.placeOverlay($event)"
    />
  </div>
</template>
