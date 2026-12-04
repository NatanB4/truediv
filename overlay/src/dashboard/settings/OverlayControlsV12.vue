<script setup>
import { t } from '../../i18n/index.js';

import { ref, useId } from 'vue';
import PixelIcon from '../../components/PixelIcon.vue';
import { LABELS, MOTIONS, THEMES } from '../../components/overlayOptions.js';
import { BASE_FONT_PX, FONT_MAX, OPACITY_MIN } from '../../settings.js';
import InterfaceSounds from './InterfaceSounds.vue';
import PositionMonitor from './PositionMonitor.vue';
import { handleRadioKey } from './radioNav.js';
import { playUiSound } from '../../uiSounds.js';

const settings = defineModel({ type: Object, required: true });

const props = defineProps({
  mode: { type: String, default: 'extended' },
  previewCorner: { type: String, default: 'top-right' },
  overlayNatural: { type: Object, default: () => ({ w: 325, h: 190 }) },
  animKey: { type: Number, default: 0 },
  // Movimento que vale agora ('full' | 'reduced'): a chave do app ou a opção do Windows.
  motion: { type: String, default: 'full' },
  focusedSettingId: { type: String, default: null },
});

const emit = defineEmits(['corner', 'show-overlay']);

const themeId = useId();
const motionId = useId();
const themeGroup = ref(null);
const motionGroup = ref(null);

const focusRing = (id) => (props.focusedSettingId === id ? '!ring-2 !ring-white transition-shadow' : '');
</script>

<template>
  <div class="lg:col-span-1 space-y-4">
    <!-- Fundo do overlay -->
    <section
      data-setting-id="visual-theme"
      tabindex="-1"
      :class="['surface-l1 rounded-2xl p-4 flex flex-col gap-3 focus:outline-none', focusRing('visual-theme')]"
    >
      <div :id="themeId" class="label">{{ LABELS.theme }}</div>
      <div
        ref="themeGroup"
        class="grid grid-cols-2 gap-2"
        role="radiogroup"
        :aria-labelledby="themeId"
        @keydown="
          handleRadioKey(
            $event,
            THEMES.map((t) => t.id),
            settings.theme,
            (v) => (settings.theme = v),
            themeGroup,
          )
        "
      >
        <button
          v-for="t in THEMES"
          :key="t.id"
          type="button"
          role="radio"
          :aria-checked="settings.theme === t.id"
          :tabindex="settings.theme === t.id ? 0 : -1"
          :class="[
            'rounded-xl p-2 text-left ring-1 transition-all space-y-1.5',
            settings.theme === t.id ? 'bg-[#222228] ring-[#f4f4f5]/75' : 'bg-[#18181c] ring-white/[0.07] hover:ring-white/20',
          ]"
          @click="
            settings.theme = t.id;
            playUiSound('click');
          "
        >
          <div class="h-8 rounded-lg ring-1 ring-white/10 flex items-center px-2" :style="{ backgroundColor: t.swatch }">
            <span class="font-mono text-[11px] text-[#f4f4f5]">+12.4</span>
          </div>
          <div class="text-xs font-medium text-[#f4f4f5]">{{ t.name }}</div>
        </button>
      </div>
    </section>

    <!-- Movimento -->
    <section
      data-setting-id="visual-motion"
      tabindex="-1"
      :class="['surface-l1 rounded-2xl p-4 flex flex-col gap-3 focus:outline-none', focusRing('visual-motion')]"
    >
      <div :id="motionId" class="label">{{ LABELS.motion }}</div>
      <div
        ref="motionGroup"
        class="grid grid-cols-2 gap-2"
        role="radiogroup"
        :aria-labelledby="motionId"
        @keydown="
          handleRadioKey(
            $event,
            MOTIONS.map((m) => m.id),
            settings.motion,
            (v) => (settings.motion = v),
            motionGroup,
          )
        "
      >
        <button
          v-for="mv in MOTIONS"
          :key="mv.id"
          type="button"
          role="radio"
          :aria-checked="settings.motion === mv.id"
          :title="mv.help"
          :aria-description="mv.help"
          :tabindex="settings.motion === mv.id ? 0 : -1"
          :class="[
            'rounded-xl p-2.5 text-left ring-1 transition-all',
            settings.motion === mv.id ? 'bg-[#222228] ring-[#f4f4f5]/75' : 'bg-[#18181c] ring-white/[0.07] hover:ring-white/20',
          ]"
          @click="
            settings.motion = mv.id;
            playUiSound('click');
          "
        >
          <div class="text-xs font-medium text-[#f4f4f5]">{{ mv.name }}</div>
          <div class="text-[11px] text-[#a1a1aa] mt-0.5">{{ mv.desc }}</div>
        </button>
      </div>
    </section>

    <!-- Opacidade e Tamanho da fonte -->
    <section
      data-setting-id="visual-opacity"
      tabindex="-1"
      :class="['surface-l1 rounded-2xl p-4 space-y-4 focus:outline-none', focusRing('visual-opacity'), focusRing('visual-font')]"
    >
      <label class="flex flex-col gap-1.5">
        <div class="flex justify-between text-xs">
          <span class="text-[#d4d4d8] font-medium">{{ LABELS.opacity }}</span>
          <span class="font-mono text-[#f4f4f5]">{{ Math.round(settings.opacity * 100) }}%</span>
        </div>
        <input v-model.number="settings.opacity" type="range" :min="OPACITY_MIN" max="1" step="0.02" class="accent-[#f4f4f5]" @input="playUiSound('tick')" />
        <span class="text-[11px] text-[#a1a1aa]">{{ LABELS.outline }}</span>
      </label>

      <div class="divider-h"></div>

      <label data-setting-id="visual-font" tabindex="-1" class="flex flex-col gap-1.5 focus:outline-none">
        <div class="flex justify-between text-xs">
          <span class="text-[#d4d4d8] font-medium">{{ LABELS.font }}</span>
          <span class="font-mono text-[#f4f4f5]">{{ t('settings.overlayControlsV12.px', { value1: Math.round(settings.fontScale * BASE_FONT_PX) }) }}</span>
        </div>
        <input v-model.number="settings.fontScale" type="range" min="0.7" :max="FONT_MAX" step="0.05" class="accent-[#f4f4f5]" @input="playUiSound('tick')" />
      </label>
    </section>

    <!-- Posição no monitor -->
    <section
      data-setting-id="visual-position"
      tabindex="-1"
      :class="['surface-l1 rounded-2xl p-4 flex flex-col gap-3 focus:outline-none', focusRing('visual-position')]"
    >
      <div class="label">{{ LABELS.position }}</div>
      <PositionMonitor
        :preview-corner="previewCorner"
        :mode="mode"
        :theme="settings.theme"
        :opacity="settings.opacity"
        :font-scale="settings.fontScale"
        :motion="motion"
        :anim-key="animKey"
        :overlay-natural="overlayNatural"
        @place="emit('corner', $event)"
      />
      <p class="text-[11px] leading-snug text-[#a1a1aa]">{{ LABELS.positionHelp }}</p>
    </section>

    <!-- Dica do loot e Janela (controles reais preservados do app) -->
    <section class="surface-l1 rounded-2xl p-4 space-y-4">
      <div data-setting-id="visual-loot-tip" tabindex="-1" :class="['rounded-lg flex flex-col gap-2 focus:outline-none', focusRing('visual-loot-tip')]">
        <div class="label">{{ t('settings.overlayControlsV12.lootTip') }}</div>
        <button
          v-if="settings.lootTipDismissed"
          type="button"
          class="self-start inline-flex items-center px-2.5 py-1.5 rounded-lg text-xs bg-[#18181c] text-[#d4d4d8] ring-1 ring-white/[0.07] hover:bg-[#222228] hover:text-white transition-colors"
          @click="settings.lootTipDismissed = false"
        >
          {{ t('settings.overlayControlsV12.showLootTip') }}
        </button>
        <span v-else class="text-[11px] text-[#a1a1aa]">{{ t('settings.overlayControlsV12.tipExplainingWhatCountsLootVisible') }}</span>
      </div>

      <div class="divider-h"></div>

      <div data-setting-id="visual-window" tabindex="-1" :class="['rounded-lg flex flex-col gap-2 focus:outline-none', focusRing('visual-window')]">
        <div class="label">{{ t('settings.overlayControlsV12.window') }}</div>
        <button
          type="button"
          class="self-start inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs bg-[#18181c] text-[#d4d4d8] ring-1 ring-white/[0.07] hover:bg-[#222228] hover:text-white transition-colors"
          @click="emit('show-overlay')"
        >
          <PixelIcon name="eye" class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
          <span>{{ t('settings.overlayControlsV12.showOverlay') }}</span>
        </button>
        <span class="text-[11px] text-[#a1a1aa]">{{ t('settings.overlayControlsV12.bringsOverlayBackScreenDisappearedMinimized') }}</span>
      </div>
    </section>

    <InterfaceSounds v-model="settings" :focused-setting-id="focusedSettingId" />
  </div>
</template>
