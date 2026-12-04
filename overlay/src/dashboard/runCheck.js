import { t } from '../i18n/index.js';
// O que o "Conferir o lucro" (RunCheck.vue) diz do mapa.
import { rateWaiting, inSeal } from '../coverage.js';

export const checkLevel = (run) => run.confidence?.level || 'firm';
// Firme de verdade: o que espera a volta ainda não é (a regra do selo, com o nível já resolvido).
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

// A linha do mapa sem motivo nenhum a listar e com a base escolhida pelo jogador.
export function checkNote(run) {
  if (!run.confidence?.manual_base) return '';
  return isFirm(run) ? t('dashboard.runCheck.confirmedProfitManuallySelectedBaseline') : t('dashboard.runCheck.manuallySelectedBaseline');
}
