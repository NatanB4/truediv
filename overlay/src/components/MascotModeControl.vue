<script setup>
import { useId } from 'vue';
import { pill } from '../dashboard/ui.js';
import { t } from '../i18n/index.js';
import { mascotVisibilityHelp, setMascotMode } from '../mascot-visibility.js';

const props = defineProps({
  settings: { type: Object, required: true },
  sessionId: { type: Number, default: null },
  label: { type: String, required: true },
});
const emit = defineEmits(['choose']);
const labelId = useId();
const helpId = useId();
const options = [
  ['guide', 'mascot.mode.guide'],
  ['on', 'mascot.mode.on'],
  ['off', 'mascot.mode.off'],
];

function choose(mode) {
  setMascotMode(props.settings, mode, props.sessionId);
  emit('choose', mode);
}
</script>

<template>
  <div class="flex flex-col gap-1">
    <span :id="labelId" class="text-[12px] font-medium text-slate-300">{{ label }}</span>
    <div class="flex flex-wrap gap-2" role="group" :aria-labelledby="labelId" :aria-describedby="helpId">
      <button
        v-for="[value, name] in options"
        :key="value"
        type="button"
        :class="pill(settings.mascotMode === value)"
        :aria-pressed="settings.mascotMode === value"
        @click="choose(value)"
      >
        {{ t(name) }}
      </button>
    </div>
    <span :id="helpId" class="text-[12px] text-slate-300">{{ mascotVisibilityHelp(settings, sessionId) }} {{ t('mascot.visibility.notice') }}</span>
  </div>
</template>
