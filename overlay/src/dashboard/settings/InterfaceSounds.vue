<script setup>
import { t } from '../../i18n/index.js';

import { useId } from 'vue';
import { playUiSound } from '../../uiSounds.js';
import SettingSwitch from './SettingSwitch.vue';

// Sons sintetizados da dashboard e das Configurações (uiSounds.js): liga, desliga e volume.
const settings = defineModel({ type: Object, required: true });
defineProps({ focusedSettingId: { type: String, default: null } });

const titleId = useId();
const helpId = useId();

function toggle(on) {
  settings.value.uiSound = on;
  if (on) playUiSound('toggleOn');
}
</script>

<template>
  <section
    data-setting-id="ui-sound"
    tabindex="-1"
    :class="['surface-l1 rounded-2xl p-4 space-y-4 focus:outline-none', focusedSettingId === 'ui-sound' && '!ring-2 !ring-white transition-shadow']"
  >
    <div class="flex items-center justify-between gap-3">
      <div>
        <div :id="titleId" class="text-xs font-medium text-[#f4f4f5]">{{ t('settings.interfaceSounds.interfaceSounds') }}</div>
        <div :id="helpId" class="text-[11px] text-[#a1a1aa]">{{ t('settings.interfaceSounds.shortSoundsClicksTabsControlsDashboard') }}</div>
      </div>
      <SettingSwitch :checked="settings.uiSound" :labelled-by="titleId" :described-by="helpId" @toggle="toggle" />
    </div>

    <label class="flex flex-col gap-1.5">
      <div class="flex justify-between text-xs">
        <span class="text-[#d4d4d8]">{{ t('common.volume') }}</span>
        <span class="font-mono text-[#f4f4f5]">{{ Math.round(settings.uiVolume * 100) }}%</span>
      </div>
      <input
        v-model.number="settings.uiVolume"
        type="range"
        min="0"
        max="1"
        step="0.05"
        :disabled="!settings.uiSound"
        class="accent-[#f4f4f5] disabled:opacity-40 disabled:cursor-not-allowed"
        @input="playUiSound('tick')"
      />
    </label>
  </section>
</template>
