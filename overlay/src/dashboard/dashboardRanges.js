import { t } from '../i18n/index.js';
// Dashboard view (maps, stats, drops) and period, remembered while the window is open.
import { computed, ref, watch } from 'vue';

// Periods filter within the selected session (selector alongside).
export const ranges = () => [
  ['today', t('dashboard.ranges.today')],
  ['week', t('dashboard.ranges.week')],
  ['month', t('dashboard.ranges.month')],
  ['all', t('dashboard.ranges.all')],
];
// Below 1100 px the header has three controls and the tabs: use short labels (with title).
export const SHORT_RANGES = { week: '7d', month: '30d' };

// Lower area: map history or stats. Applies while the window is open.
const VIEW_KEY = 'truediv.dashboardView';
// One period per view, remembered while the window is open: switching views does not
// change the other view's period. The header selector controls the active view's period.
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
