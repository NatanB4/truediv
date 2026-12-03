<script setup>
import { computed, onBeforeUnmount, ref, useId, watch } from 'vue';
import Mascot from '../../components/Mascot.vue';
import PixelIcon from '../../components/PixelIcon.vue';
import { LABELS } from '../../components/overlayOptions.js';
import { FREE_CELLS_MAX } from '../../settings.js';
import SettingSwitch from './SettingSwitch.vue';
import { playUiSound } from '../../uiSounds.js';
import sfxMeow from '../../assets/mascot/sfx/meow-1.wav';
import sfxHappy from '../../assets/mascot/sfx/meow-happy-1.wav';
import sfxAlert from '../../assets/mascot/sfx/meow-alert-1.wav';
import sfxSad from '../../assets/mascot/sfx/meow-sad-1.wav';
import sfxTip from '../../assets/mascot/sfx/tip.wav';

const settings = defineModel({ type: Object, required: true });

const props = defineProps({
  focusedSettingId: { type: String, default: null },
});

const SOUND_SAMPLES = [
  { id: 'meow', label: 'Miado', src: sfxMeow },
  { id: 'happy', label: 'Feliz / Jackpot', src: sfxHappy },
  { id: 'alert', label: 'Alerta', src: sfxAlert },
  { id: 'sad', label: 'Triste', src: sfxSad },
  { id: 'tip', label: 'Dica', src: sfxTip },
];

const showId = useId();
const showHelpId = useId();
const soundId = useId();
const soundHelpId = useId();

const mutedCount = computed(() => Object.values(settings.value.mascotMuted || {}).filter(Boolean).length);
const focusRing = (id) => (props.focusedSettingId === id ? '!ring-2 !ring-white transition-shadow' : '');

const playingSample = ref(null);
let activeAudio = null;

const clampVolume = (v) => Math.min(1, Math.max(0, Number(v) || 0));

const audible = computed(() => settings.value.mascotSound && settings.value.showMascot);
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

function toggleMascot(on) {
  settings.value.showMascot = on;
  playUiSound(on ? 'toggleOn' : 'toggleOff');
}

function toggleSound(on) {
  settings.value.mascotSound = on;
  playUiSound(on ? 'toggleOn' : 'toggleOff');
}

function replayGuide() {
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
    <div class="w-20 h-20 rounded-2xl bg-[#09090b] ring-1 ring-white/[0.08] shadow-[inset_0_1px_3px_rgba(0,0,0,0.7)] flex items-center justify-center shrink-0">
      <div class="relative inline-flex">
        <Mascot
          pose="happy"
          :still="settings.showMascot ? null : 'sad'"
          :scale="2"
          :class="['transition-opacity duration-200', !settings.showMascot && 'opacity-40']"
        />
        <svg
          v-if="!settings.showMascot"
          viewBox="0 0 24 24"
          shape-rendering="crispEdges"
          aria-hidden="true"
          class="pointer-events-none absolute inset-0 w-full h-full"
        >
          <rect x="14" y="12" width="1" height="1" fill="#7dd3fc" />
          <rect x="14" y="13" width="1" height="1" fill="#38bdf8" />
        </svg>
      </div>
    </div>
    <div class="flex-1 space-y-2">
      <div class="flex items-center justify-between">
        <div>
          <Transition name="t-text-swap" mode="out-in">
            <div :id="showId" :key="settings.showMascot ? 'hide' : 'show'" class="text-sm font-medium text-[#f4f4f5]">
              {{ settings.showMascot ? 'Esconder Breu' : 'Mostrar Breu' }}
            </div>
          </Transition>
          <div :id="showHelpId" class="text-xs text-[#a1a1aa]">
            {{
              settings.showMascot ? 'Ocultar o gatinho no overlay e na dashboard. Os avisos continuam em texto.' : 'Exibir o gatinho no overlay e na dashboard.'
            }}
          </div>
        </div>
        <SettingSwitch :checked="settings.showMascot" :labelled-by="showId" :described-by="showHelpId" @toggle="toggleMascot" />
      </div>

      <div v-if="mutedCount || settings.mascotSilencedSession != null" class="flex flex-wrap gap-2 pt-1">
        <button
          v-if="mutedCount"
          type="button"
          class="inline-flex items-center px-2.5 py-1.5 rounded-lg text-xs bg-[#18181c] text-[#d4d4d8] ring-1 ring-white/[0.07] hover:bg-[#222228] hover:text-white transition-colors"
          @click="settings.mascotMuted = {}"
        >
          Reativar dicas escondidas ({{ mutedCount }})
        </button>
        <button
          v-if="settings.mascotSilencedSession != null"
          type="button"
          class="inline-flex items-center px-2.5 py-1.5 rounded-lg text-xs bg-[#18181c] text-[#d4d4d8] ring-1 ring-white/[0.07] hover:bg-[#222228] hover:text-white transition-colors"
          @click="settings.mascotSilencedSession = null"
        >
          Reativar o Breu nesta sessão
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
      <div class="text-xs text-[#d4d4d8]">Exemplos de sons do Breu</div>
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
          <span>{{ sample.label }}</span>
        </button>
      </div>
    </div>

    <div class="divider-h"></div>

    <label data-setting-id="mascot-cells" tabindex="-1" class="flex items-center justify-between gap-3 text-xs focus:outline-none">
      <span>
        <span class="block text-[#d4d4d8]">Avisar inventário quase cheio com até</span>
        <span class="block text-[11px] text-[#a1a1aa]">Conta no Hideout. Com 0, avisa só com o inventário cheio. A grade tem 60 células.</span>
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
        <span class="text-[#a1a1aa]">espaços livres</span>
      </span>
    </label>

    <div class="divider-h"></div>

    <div data-setting-id="mascot-guide" tabindex="-1" class="flex items-center justify-between gap-3 text-xs focus:outline-none">
      <div>
        <div class="text-[#d4d4d8]">Guia da primeira sessão</div>
        <div v-if="!settings.showMascot" class="text-[11px] text-[#a1a1aa]">O Breu está escondido no overlay e na dashboard.</div>
      </div>
      <button
        type="button"
        :disabled="!settings.showMascot"
        :class="[
          'inline-flex items-center px-2.5 py-1.5 rounded-lg text-xs transition-colors',
          !settings.showMascot
            ? 'bg-[#18181c] text-[#52525b] ring-1 ring-white/[0.04] cursor-not-allowed'
            : 'bg-[#18181c] text-[#d4d4d8] ring-1 ring-white/[0.07] hover:bg-[#222228] hover:text-white',
        ]"
        @click="replayGuide"
      >
        Rever o guia do Breu
      </button>
    </div>
  </section>
</template>
