<script setup>
import { pill } from '../dashboard/ui.js';
import { CORNERS } from '../dashboard/settings/corners.js';
import { BASE_FONT_PX, FONT_MAX, OPACITY_MIN } from '../settings.js';
import MascotSettings from './MascotSettings.vue';
import { MODES, MODE_NAME } from './modes.js';
import { LABELS, MOTIONS, THEMES } from './overlayOptions.js';

// Ajustes visuais no painel do próprio overlay, com os mesmos rótulos das Configurações da dashboard (o localStorage é
// compartilhado; o modo vai pelo processo principal). Os cantos são a alternativa a arrastar.
const settings = defineModel({ type: Object, required: true });
defineProps({ mode: { type: String, default: 'extended' }, sessionId: { type: Number, default: null } });
defineEmits(['mode', 'corner']);
</script>

<template>
  <div class="flex flex-col gap-1">
    <span class="text-[12px] font-medium text-slate-300">{{ LABELS.mode }}</span>
    <!-- Selecionado no mesmo estilo dos outros grupos. -->
    <div class="flex flex-wrap gap-2" role="radiogroup" :aria-label="LABELS.mode">
      <button v-for="key in MODES" :key="key" role="radio" :aria-checked="mode === key" :class="pill(mode === key)" @click="$emit('mode', key)">
        {{ MODE_NAME[key] }}
      </button>
    </div>
  </div>
  <label class="flex flex-col gap-1">
    <span class="text-[12px] font-medium text-slate-300">{{ LABELS.opacity }} {{ Math.round(settings.opacity * 100) }}%</span>
    <input v-model.number="settings.opacity" class="accent-gold" type="range" :min="OPACITY_MIN" max="1" step="0.02" />
    <span class="text-[12px] text-slate-300">{{ LABELS.outline }}</span>
  </label>
  <label class="flex flex-col gap-1">
    <span class="text-[12px] font-medium text-slate-300">{{ LABELS.font }} {{ Math.round(settings.fontScale * BASE_FONT_PX) }} px</span>
    <input v-model.number="settings.fontScale" class="accent-gold" type="range" min="0.7" :max="FONT_MAX" step="0.05" />
  </label>
  <div class="flex flex-col gap-1">
    <span class="text-[12px] font-medium text-slate-300">{{ LABELS.theme }}</span>
    <div class="flex gap-2">
      <button v-for="t in THEMES" :key="t.id" :class="pill(settings.theme === t.id)" :aria-pressed="settings.theme === t.id" @click="settings.theme = t.id">
        {{ t.name }}
      </button>
    </div>
  </div>
  <div class="flex flex-col gap-1">
    <span class="text-[12px] font-medium text-slate-300">{{ LABELS.motion }}</span>
    <div class="flex gap-2" role="radiogroup" :aria-label="LABELS.motion">
      <button
        v-for="mv in MOTIONS"
        :key="mv.id"
        role="radio"
        :aria-checked="settings.motion === mv.id"
        :class="pill(settings.motion === mv.id)"
        @click="settings.motion = mv.id"
      >
        {{ mv.name }}
      </button>
    </div>
    <span class="text-[12px] text-slate-300">{{ MOTIONS[1].help }}</span>
  </div>
  <div class="flex flex-col gap-1">
    <span class="text-[12px] font-medium text-slate-300">{{ LABELS.position }}</span>
    <div class="flex flex-wrap gap-2">
      <button v-for="c in CORNERS" :key="c.id" :class="pill(false)" @click="$emit('corner', c.id)">{{ c.label }}</button>
    </div>
    <span class="text-[12px] text-slate-300">{{ LABELS.positionHelp }}</span>
  </div>
  <MascotSettings v-model="settings" :session-id="sessionId" />
</template>
