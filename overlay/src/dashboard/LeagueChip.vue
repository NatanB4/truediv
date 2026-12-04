<script setup>
import { t } from '../i18n/index.js';

// Liga em uso (W7), sempre à vista e a um clique de confirmar ou trocar. Duas formas:
// - `icon`: botão do cabeçalho (o cabeçalho não tem espaço para o nome; ele vai no title), com um
//   ponto âmbar enquanto a liga pede atenção (sem confirmação, ou fora da lista do servidor). Só em
//   janela de 1280 px ou mais: abaixo disso o cabeçalho não tem os 36 px do botão (o chip de estado
//   iria para baixo das abas), e a liga fica no rodapé e na faixa;
// - `line`: o nome por extenso no rodapé ("Liga: Runes of Aldur"), em qualquer largura.
// A liga nunca é escolhida em silêncio: sem confirmação do jogador as duas formas ficam em alerta.
import { computed } from 'vue';
import { GlobeAmericasIcon } from '@heroicons/vue/24/outline';
import { leagueChip } from '../league.js';

const props = defineProps({
  // state.league do motor; null com motor anterior à W7 (nada aparece).
  league: { type: Object, default: null },
  variant: { type: String, default: 'icon' },
  buttonClass: { type: String, default: '' },
});
defineEmits(['open']);
const chip = computed(() => leagueChip(props.league));
</script>

<template>
  <button
    v-if="chip && variant === 'icon'"
    type="button"
    data-guide="league"
    :class="[buttonClass, 'relative max-[1279px]:hidden', chip.tone === 'warn' && '!text-amber-300']"
    :title="chip.title"
    :aria-label="t('dashboard.leagueChip.description', { text: chip.text, title: chip.title })"
    @click="$emit('open')"
  >
    <GlobeAmericasIcon class="w-[18px] h-[18px]" aria-hidden="true" />
    <span v-if="chip.tone === 'warn'" class="absolute top-1 right-1 w-2 h-2 rounded-full bg-amber-400" aria-hidden="true"></span>
  </button>
  <button
    v-else-if="chip"
    type="button"
    class="shrink-0 max-w-[50%] truncate rounded px-1 text-slate-300 hover:text-white hover:bg-white/10"
    :title="chip.title"
    @click="$emit('open')"
  >
    {{ t('dashboard.leagueChip.league') }} <span :class="chip.tone === 'warn' ? 'text-amber-200' : 'text-slate-100'">{{ chip.text }}</span>
  </button>
</template>
