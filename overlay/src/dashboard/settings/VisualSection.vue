<script setup>
import { t } from '../../i18n/index.js';

import { computed, onBeforeUnmount, ref, useId, watch } from 'vue';
import { MODES } from '../../components/modes.js';
import { LABELS } from '../../components/overlayOptions.js';
import { useReducedMotion } from '../../effects.js';
import OverlayControlsV12 from './OverlayControlsV12.vue';
import OverlayPreview from './OverlayPreview.vue';
import { findCorner } from './corners.js';
import { handleRadioKey } from './radioNav.js';
import { playUiSound } from '../../uiSounds.js';

const settings = defineModel({ type: Object, required: true });
const previewCorner = defineModel('corner', { type: String, default: 'top-right' });

const props = defineProps({
  mode: { type: String, default: 'extended' },
  focusedSettingId: { type: String, default: null },
});

const emit = defineEmits(['mode', 'corner', 'show-overlay']);

const MODE_CARDS = [
  {
    id: 'extended',
    get name() {
      return t('settings.visualSection.extended');
    },
    get desc() {
      return t('settings.visualSection.profitSessionLootList');
    },
  },
  {
    id: 'compact',
    get name() {
      return t('settings.visualSection.compact');
    },
    get desc() {
      return t('settings.visualSection.mapProfitCurrentRate');
    },
  },
  {
    id: 'minimal',
    get name() {
      return t('settings.visualSection.minimal');
    },
    get desc() {
      return t('settings.visualSection.thinHorizontalBar');
    },
  },
];

// As prévias se movem como o overlay: a chave do app ou a opção do Windows.
const reducedMotion = useReducedMotion(settings);
const motion = computed(() => (reducedMotion.value ? 'reduced' : 'full'));
const animKey = ref(0);
const modeId = useId();
const modeGroup = ref(null);

watch(
  () => [props.mode, settings.value.theme, settings.value.motion],
  () => {
    animKey.value += 1;
  },
);

function onCorner(corner) {
  previewCorner.value = corner;
  emit('corner', corner);
}

const overlayMeasureRef = ref(null);
const overlayNatural = ref({ w: 325, h: 190 });
let overlayObserver = null;

watch(overlayMeasureRef, (el) => {
  overlayObserver?.disconnect();
  if (!el) return;
  const sync = () => {
    if (el.offsetWidth > 0 && el.offsetHeight > 0) {
      overlayNatural.value = { w: el.offsetWidth, h: el.offsetHeight };
    }
  };
  sync();
  overlayObserver = new ResizeObserver(sync);
  overlayObserver.observe(el);
});

onBeforeUnmount(() => overlayObserver?.disconnect());

const activeCorner = computed(() => findCorner(previewCorner.value));
const focusRing = (id) => (props.focusedSettingId === id ? '!ring-2 !ring-white transition-shadow' : '');
</script>

<template>
  <div class="grid grid-cols-1 lg:grid-cols-3 gap-5 items-start">
    <OverlayControlsV12
      v-model="settings"
      :mode="mode"
      :preview-corner="previewCorner"
      :overlay-natural="overlayNatural"
      :anim-key="animKey"
      :motion="motion"
      :focused-setting-id="focusedSettingId"
      @corner="onCorner"
      @show-overlay="emit('show-overlay')"
    />

    <div class="lg:col-span-2 lg:sticky lg:top-0 space-y-4">
      <section
        data-setting-id="visual-preview"
        tabindex="-1"
        :class="['surface-l1 rounded-2xl p-5 flex flex-col gap-3.5 focus:outline-none', focusRing('visual-preview')]"
      >
        <div class="label">{{ t('settings.visualSection.overlayPreviewSampleData') }}</div>
        <div aria-hidden="true" class="settings-preview-host relative w-full h-[340px] rounded-xl overflow-hidden ring-1 ring-white/[0.08] bg-[#09090b]">
          <div class="absolute inset-0 bg-black/20 pointer-events-none" aria-hidden="true"></div>
          <div :class="['absolute z-10 pointer-events-none', activeCorner.previewPos]">
            <div :key="motion === 'full' ? previewCorner : 'static'" :class="motion === 'full' ? 't-panel-enter-active' : ''">
              <div ref="overlayMeasureRef" class="inline-block">
                <OverlayPreview
                  :mode="mode"
                  :theme="settings.theme"
                  :opacity="settings.opacity"
                  :font-scale="settings.fontScale"
                  :motion="motion"
                  :anim-key="animKey"
                />
              </div>
            </div>
          </div>
        </div>
      </section>

      <section
        data-setting-id="visual-mode"
        tabindex="-1"
        :class="['surface-l1 rounded-2xl p-5 flex flex-col gap-3.5 focus:outline-none', focusRing('visual-mode')]"
      >
        <div :id="modeId" class="label">{{ LABELS.mode }}</div>
        <div
          ref="modeGroup"
          class="grid grid-cols-3 gap-3"
          role="radiogroup"
          :aria-labelledby="modeId"
          @keydown="handleRadioKey($event, MODES, mode, (v) => emit('mode', v), modeGroup)"
        >
          <button
            v-for="m in MODE_CARDS"
            :key="m.id"
            type="button"
            role="radio"
            :aria-checked="mode === m.id"
            :tabindex="mode === m.id ? 0 : -1"
            :class="[
              'rounded-xl p-3 text-left transition-all ring-1 flex flex-col gap-2.5',
              mode === m.id
                ? 'bg-[#222228] ring-[#f4f4f5]/75 shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
                : 'bg-[#18181c] ring-white/[0.07] hover:ring-white/20',
            ]"
            @click="
              emit('mode', m.id);
              playUiSound('click');
            "
          >
            <div class="h-12 rounded-lg bg-[#09090b] ring-1 ring-white/[0.06] p-2 flex flex-col justify-between" aria-hidden="true">
              <template v-if="m.id === 'extended'">
                <div class="flex justify-between">
                  <div class="w-10 h-1.5 rounded-full bg-white/25"></div>
                  <div class="w-3 h-1.5 rounded-full bg-[#86c5a3]/70"></div>
                </div>
                <div class="w-14 h-2 rounded bg-[#f4f4f5]/80"></div>
                <div class="space-y-1">
                  <div class="w-full h-1 rounded-full bg-white/15"></div>
                  <div class="w-4/5 h-1 rounded-full bg-white/10"></div>
                </div>
              </template>
              <template v-else-if="m.id === 'compact'">
                <div class="flex justify-between">
                  <div class="w-8 h-1.5 rounded-full bg-white/25"></div>
                  <div class="w-3 h-1.5 rounded-full bg-[#86c5a3]/70"></div>
                </div>
                <div class="w-12 h-2.5 rounded bg-[#f4f4f5]/80"></div>
                <div class="w-10 h-1 rounded-full bg-white/15"></div>
              </template>
              <template v-else>
                <div class="my-auto h-4 rounded-full bg-white/[0.06] ring-1 ring-white/10 px-2 flex items-center justify-between">
                  <div class="w-8 h-1.5 rounded-full bg-[#f4f4f5]/85"></div>
                  <div class="w-6 h-1 rounded-full bg-white/25"></div>
                </div>
              </template>
            </div>
            <div>
              <div class="text-xs font-medium text-[#f4f4f5]">{{ m.name }}</div>
              <div class="text-[11px] text-[#a1a1aa] leading-snug">{{ m.desc }}</div>
            </div>
          </button>
        </div>
      </section>
    </div>
  </div>
</template>
