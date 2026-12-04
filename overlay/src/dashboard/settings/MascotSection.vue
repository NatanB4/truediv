<script setup>
import { t } from '../../i18n/index.js';

import { computed, onBeforeUnmount, ref, useId, watch } from 'vue';
import Mascot from '../../components/Mascot.vue';
import MascotModeControl from '../../components/MascotModeControl.vue';
import PixelIcon from '../../components/PixelIcon.vue';
import { LABELS } from '../../components/overlayOptions.js';
import { FREE_CELLS_MAX } from '../../settings.js';
import SettingSwitch from './SettingSwitch.vue';
import { playUiSound } from '../../uiSounds.js';
import { mascotStatus } from '../../mascot-visibility.js';
import sfxMeow from '../../assets/mascot/sfx/meow-1.wav';
import sfxHappy from '../../assets/mascot/sfx/meow-happy-1.wav';
import sfxAlert from '../../assets/mascot/sfx/meow-alert-1.wav';
import sfxSad from '../../assets/mascot/sfx/meow-sad-1.wav';
import sfxTip from '../../assets/mascot/sfx/tip.wav';

const settings = defineModel({ type: Object, required: true });

const props = defineProps({
  focusedSettingId: { type: String, default: null },
  sessionId: { type: Number, default: null },
});

const SOUND_SAMPLES = [
  { id: 'meow', labelKey: 'settings.mascot.meow', src: sfxMeow },
  { id: 'happy', labelKey: 'settings.mascot.happy', src: sfxHappy },
  { id: 'alert', labelKey: 'settings.mascot.alert', src: sfxAlert },
  { id: 'sad', labelKey: 'settings.mascot.sad', src: sfxSad },
  { id: 'tip', labelKey: 'settings.mascot.tip', src: sfxTip },
];

const soundId = useId();
const soundHelpId = useId();

const mutedCount = computed(() => Object.values(settings.value.mascotMuted || {}).filter(Boolean).length);
const focusRing = (id) => (props.focusedSettingId === id ? '!ring-2 !ring-white transition-shadow' : '');

const playingSample = ref(null);
let activeAudio = null;

const clampVolume = (v) => Math.min(1, Math.max(0, Number(v) || 0));

const status = computed(() => mascotStatus(settings.value, props.sessionId));
const visible = computed(() => status.value === 'visible');
const audible = computed(() => settings.value.mascotSound && visible.value);
const sampleVolume = () => (audible.value ? clampVolume(settings.value.mascotVolume) : 0);

function stopSample() {
  if (activeAudio) {
    activeAudio.pause();
    activeAudio = null;
  }
  playingSample.value = null;
}

function playSample(sample) {
  stopSample();
  if (!sampleVolume()) return; // desligado, escondido ou volume zero: nenhum som
  const audio = new Audio(sample.src);
  audio.volume = sampleVolume();
  activeAudio = audio;
  playingSample.value = sample.id;
  audio.onended = () => {
    if (playingSample.value === sample.id) playingSample.value = null;
    if (activeAudio === audio) activeAudio = null;
  };
  audio.play().catch(() => {
    if (playingSample.value === sample.id) playingSample.value = null;
    if (activeAudio === audio) activeAudio = null;
  });
}

// O exemplo que está tocando segue o volume na hora e para quando os sons são desligados, o Breu é escondido ou o volume vai a zero.
watch(
  sampleVolume,
  (volume) => {
    if (!volume) stopSample();
    else if (activeAudio) activeAudio.volume = volume;
  },
  { flush: 'sync' },
);

onBeforeUnmount(stopSample);

function toggleSound(on) {
  settings.value.mascotSound = on;
  playUiSound(on ? 'toggleOn' : 'toggleOff');
}

function replayGuide() {
  if (settings.value.guide === 'done') settings.value.guideSessionId = null;
  settings.value.guideStep = 0;
  settings.value.guide = 'new';
}
</script>

<template>
  <section
    data-setting-id="mascot-show"
    tabindex="-1"
    :class="['surface-l1 rounded-2xl p-5 flex items-center gap-5 focus:outline-none', focusRing('mascot-show')]"
  >
    <div
      v-if="visible"
      class="w-20 h-20 rounded-2xl bg-[#09090b] ring-1 ring-white/[0.08] shadow-[inset_0_1px_3px_rgba(0,0,0,0.7)] flex items-center justify-center shrink-0"
    >
      <Mascot pose="happy" :scale="2" />
    </div>
    <div class="flex-1 space-y-2">
      <MascotModeControl
        :settings="settings"
        :session-id="sessionId"
        :label="t('settings.mascot.showBreu')"
        @choose="playUiSound($event === 'off' ? 'toggleOff' : 'toggleOn')"
      />

      <div v-if="mutedCount || status === 'silenced'" class="flex flex-wrap gap-2 pt-1">
        <button
          v-if="mutedCount"
          type="button"
          class="inline-flex items-center px-2.5 py-1.5 rounded-lg text-xs bg-[#18181c] text-[#d4d4d8] ring-1 ring-white/[0.07] hover:bg-[#222228] hover:text-white transition-colors"
          @click="settings.mascotMuted = {}"
        >
          {{ t('settings.mascot.restoreTips', { count: mutedCount }) }}
        </button>
        <button
          v-if="status === 'silenced'"
          type="button"
          class="inline-flex items-center px-2.5 py-1.5 rounded-lg text-xs bg-[#18181c] text-[#d4d4d8] ring-1 ring-white/[0.07] hover:bg-[#222228] hover:text-white transition-colors"
          @click="settings.mascotSilencedSession = null"
        >
          {{ t('settings.mascot.unmuteSession') }}
        </button>
      </div>
    </div>
  </section>

  <div class="divider-h"></div>

  <section
    data-setting-id="mascot-sound"
    tabindex="-1"
    :class="['surface-l1 rounded-2xl p-4 space-y-4 focus:outline-none', focusRing('mascot-sound'), focusRing('mascot-cells'), focusRing('mascot-guide')]"
  >
    <div class="flex items-center justify-between">
      <div>
        <div :id="soundId" class="text-xs font-medium text-[#f4f4f5]">{{ LABELS.sound }}</div>
        <div :id="soundHelpId" class="text-[11px] text-[#a1a1aa]">{{ LABELS.soundHelp }}</div>
      </div>
      <SettingSwitch :checked="settings.mascotSound" :labelled-by="soundId" :described-by="soundHelpId" @toggle="toggleSound" />
    </div>

    <label class="flex flex-col gap-1.5">
      <div class="flex justify-between text-xs">
        <span class="text-[#d4d4d8]">{{ LABELS.volume }}</span>
        <span class="font-mono text-[#f4f4f5]">{{ Math.round(settings.mascotVolume * 100) }}%</span>
      </div>
      <input
        v-model.number="settings.mascotVolume"
        type="range"
        min="0"
        max="1"
        step="0.05"
        :disabled="!settings.mascotSound"
        class="accent-[#f4f4f5] disabled:opacity-40 disabled:cursor-not-allowed"
        @input="playUiSound('tick')"
      />
    </label>

    <div class="space-y-2">
      <div class="text-xs text-[#d4d4d8]">{{ t('settings.mascot.soundExamples') }}</div>
      <div class="flex flex-wrap gap-1.5">
        <button
          v-for="sample in SOUND_SAMPLES"
          :key="sample.id"
          type="button"
          :disabled="!audible"
          :class="[
            'inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs transition-colors',
            !audible
              ? 'bg-[#18181c] text-[#52525b] ring-1 ring-white/[0.04] cursor-not-allowed'
              : playingSample === sample.id
                ? 'bg-white text-[#09090b] font-medium'
                : 'bg-[#18181c] text-[#d4d4d8] ring-1 ring-white/[0.07] hover:bg-[#222228] hover:text-white',
          ]"
          @click="playSample(sample)"
        >
          <PixelIcon name="volume-2" class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
          <span>{{ t(sample.labelKey) }}</span>
        </button>
      </div>
    </div>

    <div class="divider-h"></div>

    <label data-setting-id="mascot-cells" tabindex="-1" class="flex items-center justify-between gap-3 text-xs focus:outline-none">
      <span>
        <span class="block text-[#d4d4d8]">{{ t('settings.mascot.inventoryThreshold') }}</span>
        <span class="block text-[11px] text-[#a1a1aa]">{{ t('settings.mascot.inventoryThresholdHelp') }}</span>
      </span>
      <span class="flex items-center gap-2">
        <input
          v-model.number="settings.freeCellsLimit"
          type="number"
          min="0"
          :max="FREE_CELLS_MAX"
          step="1"
          class="w-16 h-8 px-2 rounded-lg bg-[#18181c] ring-1 ring-white/10 font-mono text-right text-[#f4f4f5]"
        />
        <span class="text-[#a1a1aa]">{{ t('settings.mascot.freeSlots') }}</span>
      </span>
    </label>

    <div class="divider-h"></div>

    <div data-setting-id="mascot-guide" tabindex="-1" class="flex items-center justify-between gap-3 text-xs focus:outline-none">
      <div>
        <div class="text-[#d4d4d8]">{{ t('settings.mascot.firstSessionGuide') }}</div>
        <div v-if="!visible" class="text-[11px] text-[#a1a1aa]">{{ t('settings.mascot.hiddenInfo') }}</div>
      </div>
      <button
        type="button"
        :disabled="!visible"
        :class="[
          'inline-flex items-center px-2.5 py-1.5 rounded-lg text-xs transition-colors',
          !visible
            ? 'bg-[#18181c] text-[#52525b] ring-1 ring-white/[0.04] cursor-not-allowed'
            : 'bg-[#18181c] text-[#d4d4d8] ring-1 ring-white/[0.07] hover:bg-[#222228] hover:text-white',
        ]"
        @click="replayGuide"
      >
        {{ t('settings.mascot.replayGuide') }}
      </button>
    </div>
  </section>
</template>
