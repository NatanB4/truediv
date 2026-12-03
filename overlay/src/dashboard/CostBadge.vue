<script setup>
import { computed } from 'vue';
import { ArrowDownCircleIcon, ExclamationCircleIcon, MinusCircleIcon } from '@heroicons/vue/16/solid';

// O leitor de tela ouve só o rótulo (o selo fica dentro do botão da linha); a frase vai no title.
// Selo do custo do mapa (Sprint 6): o que a estratégia previa contra o que sumiu do
// inventário antes de entrar. Só informa; o custo se edita no painel do mapa.
const props = defineProps({
  check: { type: String, default: null },
  // Com texto: "Sumiu do inventário" ao lado do ícone (painel do custo); sem: só o ícone (tabela).
  // Sumir não prova gasto (o item pode ter ido para o baú): o selo diz só o que foi visto.
  labeled: Boolean,
});
const BADGES = {
  // Ícone neutro: sumir não é confirmação de gasto (verde e ✓ ficam para confirmação de verdade).
  confirmed: {
    icon: ArrowDownCircleIcon,
    color: 'text-slate-300',
    label: 'Sumiu do inventário',
    detail:
      'Os itens de catálogo da estratégia sumiram do inventário antes do mapa. Sumir não prova o gasto: o item pode ter ido para o baú. Tablets com usos, waystones e itens fora do catálogo não são conferidos.',
  },
  unseen: {
    icon: MinusCircleIcon,
    color: 'text-slate-300',
    label: 'Não sumiu do inventário',
    detail: 'Nenhum item de catálogo da estratégia sumiu do inventário: inventário não lido antes do mapa ou estratégia não usada.',
  },
  partial: {
    icon: ExclamationCircleIcon,
    color: 'text-amber-300',
    label: 'Sumiu em parte',
    detail:
      'Só parte dos itens de catálogo da estratégia sumiu do inventário antes do mapa. Tablets com usos, waystones e itens fora do catálogo não são conferidos.',
  },
};
const badge = computed(() => BADGES[props.check] || null);
const title = computed(() => badge.value && `${badge.value.label}. ${badge.value.detail}${props.labeled ? '' : ' Abra o mapa para editar o custo.'}`);
</script>

<template>
  <span v-if="badge" :class="['inline-flex items-center gap-1 shrink-0', badge.color]" :title="title" role="img" :aria-label="badge.label">
    <component :is="badge.icon" class="w-3.5 h-3.5" />
    <span v-if="labeled" class="text-[11px]">{{ badge.label }}</span>
  </span>
</template>
