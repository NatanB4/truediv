import { t } from '../i18n/index.js';
// Vista (mapas, estatísticas, drops) e período da dashboard, lembrados enquanto a janela estiver aberta.
import { computed, ref, watch } from 'vue';

// Os períodos filtram dentro da sessão escolhida (seletor ao lado).
export const ranges = () => [
  ['today', t('dashboard.ranges.today')],
  ['week', t('dashboard.ranges.week')],
  ['month', t('dashboard.ranges.month')],
  ['all', t('dashboard.ranges.all')],
];
// Abaixo de 1100 px o cabeçalho tem três controles e as abas: rótulos curtos (com title).
export const SHORT_RANGES = { week: '7d', month: '30d' };

// Área de baixo: histórico de mapas ou estatísticas. Vale enquanto a janela estiver aberta.
const VIEW_KEY = 'truediv.dashboardView';
// Um período por vista, lembrado enquanto a janela estiver aberta: trocar de vista não
// muda o período da outra. O seletor do cabeçalho controla o da vista ativa.
const RANGE_IDS = ranges().map(([key]) => key);
const MAPS_RANGE = 'truediv.mapsRange';
const STATS_RANGE = 'truediv.statsRange';
const savedRange = (key) => (RANGE_IDS.includes(sessionStorage.getItem(key)) ? sessionStorage.getItem(key) : null);

export function useDashboardRanges() {
  const view = ref(['stats', 'drops'].includes(sessionStorage.getItem(VIEW_KEY)) ? sessionStorage.getItem(VIEW_KEY) : 'maps');
  const mapsRange = ref(savedRange(MAPS_RANGE) || 'all');
  const statsRange = ref(savedRange(STATS_RANGE) || 'all');
  watch(mapsRange, (value) => sessionStorage.setItem(MAPS_RANGE, value));
  watch(statsRange, (value) => sessionStorage.setItem(STATS_RANGE, value));
  watch(view, (value) => sessionStorage.setItem(VIEW_KEY, value));
  const range = computed({
    get: () => (view.value === 'maps' ? mapsRange.value : statsRange.value),
    set: (value) => {
      if (view.value !== 'maps') statsRange.value = value;
      else mapsRange.value = value;
    },
  });
  return { view, mapsRange, statsRange, range };
}
