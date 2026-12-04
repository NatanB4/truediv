<script setup>
import { t } from '../i18n/index.js';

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
    get label() {
      return t('dashboard.costBadge.removedInventory');
    },
    get detail() {
      return t('dashboard.costBadge.strategySCatalogItemsDisappearedInventory');
    },
  },
  unseen: {
    icon: MinusCircleIcon,
    color: 'text-slate-300',
    get label() {
      return t('dashboard.costBadge.stillInventory');
    },
    get detail() {
      return t('dashboard.costBadge.catalogItemsStrategyDisappearedInventoryWasn');
    },
  },
  partial: {
    icon: ExclamationCircleIcon,
    color: 'text-amber-300',
    get label() {
      return t('dashboard.costBadge.partiallyRemoved');
    },
    get detail() {
      return t('dashboard.costBadge.someStrategySCatalogItemsDisappeared');
    },
  },
};
const badge = computed(() => BADGES[props.check] || null);
const title = computed(() => badge.value && `${badge.value.label}. ${badge.value.detail}${props.labeled ? '' : t('dashboard.costBadge.openMapEditCost')}`);
</script>

<template>
  <span v-if="badge" :class="['inline-flex items-center gap-1 shrink-0', badge.color]" :title="title" role="img" :aria-label="badge.label">
    <component :is="badge.icon" class="w-3.5 h-3.5" />
    <span v-if="labeled" class="text-[11px]">{{ badge.label }}</span>
  </span>
</template>
