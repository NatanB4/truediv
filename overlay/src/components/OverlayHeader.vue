<script setup>
import { t } from '../i18n/index.js';

import BrandLogo from './BrandLogo.vue';
import { computed } from 'vue';
import {
  ArrowsPointingInIcon,
  ArrowsPointingOutIcon,
  Bars2Icon,
  ChartBarSquareIcon,
  Cog6ToothIcon,
  CursorArrowRaysIcon,
  EyeSlashIcon,
} from '@heroicons/vue/24/outline';
import { injectReducedMotion } from '../effects.js';
import { engineStartingText } from '../engineTexts.js';
import { MODE_LABEL, NEXT_MODE } from './modes.js';

const props = defineProps({
  hovered: Boolean,
  passthrough: Boolean,
  // Com "clique atravessa", cursor sobre a barra: ela recebe o mouse e dá para arrastar.
  barHover: Boolean,
  mode: { type: String, default: 'extended' },
  location: { type: String, default: 'unknown' },
  statusText: { type: String, default: engineStartingText },
  icon: { type: String, default: null },
  // Tempo do mapa ativo (exibido à direita quando não está em hover nos botões).
  time: { type: String, default: '' },
  // Aviso curto ao trocar de modo ("Modo compacto"), no lugar do status.
  toast: { type: String, default: '' },
  // Escala do texto do usuário (1 = 100%).
  scale: { type: Number, default: 1 },
});
const large = computed(() => props.scale > 1.2);
const reducedMotion = injectReducedMotion();
defineEmits(['settings', 'next-mode', 'dashboard', 'toggle-passthrough', 'hide']);

// Ícone do modo de destino: o botão mostra para onde vai.
const ICONS = { extended: ArrowsPointingOutIcon, compact: ArrowsPointingInIcon, minimal: Bars2Icon };
const next = computed(() => NEXT_MODE[props.mode]);
const modeTitle = computed(() => t('overlay.header.currentModeClick', { value1: MODE_LABEL[props.mode], value2: MODE_LABEL[next.value] }));
const dotClass = computed(() => {
  const pulse = !reducedMotion.value ? 'animate-pulse motion-reduce:animate-none' : '';
  return { map: `bg-emerald-400 ${pulse}`, hideout: 'bg-sky-400', loading: `bg-amber-300 ${pulse}` }[props.location] || 'bg-slate-400';
});
const button = 'w-6 h-6 rounded-md flex items-center justify-center text-slate-300 hover:text-white hover:bg-white/10 transition-colors';
</script>

<template>
  <div
    :class="[
      'drag relative flex items-center justify-between gap-2 px-[0.75em] py-[0.42em] shrink-0 border-b border-white/[0.08] transition-colors duration-150 motion-reduce:transition-none',
      barHover && 'bg-white/[0.06]',
    ]"
  >
    <div :class="['flex items-center gap-[0.55em] min-w-0', hovered && 'pr-[132px]']">
      <!-- Com aviso, o nome sai para o texto caber no espaço do status. -->
      <!-- Com texto grande (> 120%), fica só o símbolo da marca e o status cabe. -->
      <BrandLogo v-if="!toast" size="xs" :variant="large ? 'mark' : 'lockup'" />
      <span class="flex items-center gap-[0.35em] text-[0.74em] text-[#d4d4d8] min-w-0" aria-live="polite">
        <span :class="['w-[0.42em] h-[0.42em] rounded-full shrink-0', dotClass]"></span>
        <span :class="['truncate', toast && 'text-white font-medium']">{{ toast || statusText }}</span>
      </span>
    </div>
    <span
      :class="[
        'flex items-center gap-[0.5em] font-mono text-[0.72em] text-[#a1a1aa] tabular-nums shrink-0 transition-opacity duration-150 motion-reduce:transition-none',
        hovered && 'opacity-0',
      ]"
    >
      <!-- Os botões somem fora do hover: sem este sinal, ninguém vê que o clique está atravessando. -->
      <span v-if="passthrough" class="text-rose-300" role="img" :aria-label="t('overlay.header.clickThrough')"
        ><CursorArrowRaysIcon class="w-[1.3em] h-[1.3em]"
      /></span>
      {{ time || '–' }}
    </span>
    <!-- Opacidade, não display:none: a área no-drag precisa existir para o Windows
         entregar o mouse ao app; sem ela a barra vira zona de arrastar e os botões somem. -->
    <div
      :class="[
        'no-drag absolute right-[0.35em] top-1/2 -translate-y-1/2 flex items-center gap-0.5 transition-opacity duration-200 motion-reduce:transition-none',
        hovered ? 'opacity-100' : 'opacity-0',
      ]"
    >
      <button :class="button" :title="t('overlay.header.openDashboard')" :aria-label="t('overlay.header.openDashboard')" @click="$emit('dashboard')">
        <ChartBarSquareIcon class="w-4 h-4" />
      </button>
      <button :class="button" :title="modeTitle" :aria-label="modeTitle" @click="$emit('next-mode')"><component :is="ICONS[next]" class="w-4 h-4" /></button>
      <button
        :class="[button, passthrough ? '!text-rose-300 bg-rose-500/20 hover:!bg-rose-500/30' : '']"
        :title="t('overlay.header.clickThroughBarRemainsClickable')"
        :aria-label="t('overlay.header.clickThrough2')"
        :aria-pressed="passthrough"
        @click="$emit('toggle-passthrough')"
      >
        <CursorArrowRaysIcon class="w-4 h-4" />
      </button>
      <button :class="button" :title="t('settings.title')" :aria-label="t('settings.title')" @click="$emit('settings')">
        <Cog6ToothIcon class="w-4 h-4" />
      </button>
      <button :class="button" :title="t('overlay.header.hideOverlay')" :aria-label="t('overlay.header.hideOverlay')" @click="$emit('hide')">
        <EyeSlashIcon class="w-4 h-4" />
      </button>
    </div>
  </div>
</template>

<style scoped>
.drag {
  -webkit-app-region: drag;
}
.no-drag {
  -webkit-app-region: no-drag;
}
</style>
