import { t } from '../i18n/index.js';
// What "Review profit" (RunCheck.vue) says about the map.
import { rateWaiting, inSeal } from '../coverage.js';

export const checkLevel = (run) => run.confidence?.level || 'firm';
// Truly firm: a map awaiting return is not firm yet (the badge rule, with the level already resolved).
const isFirm = (run) => checkLevel(run) === 'firm' && inSeal({ state: run.state, confidence: { level: checkLevel(run) } });

const TITLE = {
  get firm() {
    return t('dashboard.runCheck.confirmedProfit');
  },
  get approx() {
    return t('dashboard.runCheck.estimated');
  },
  get unknown() {
    return t('dashboard.runCheck.incomplete');
  },
};
export const checkTitle = (run) => (checkLevel(run) === 'firm' && !isFirm(run) ? rateWaiting() : TITLE[checkLevel(run)]);

// The map line when there are no reasons to list and the player chose its baseline.
export function checkNote(run) {
  if (!run.confidence?.manual_base) return '';
  return isFirm(run) ? t('dashboard.runCheck.confirmedProfitManuallySelectedBaseline') : t('dashboard.runCheck.manuallySelectedBaseline');
}
