import { t } from '../i18n/index.js';
// Modos do overlay: um papel por modo (mínimo para o mapa, compacto para um relance,
// estendido = compacto + loot).
export const MODES = ['extended', 'compact', 'minimal'];
export const MODE_LABEL = {
  get extended() {
    return t('overlay.modes.extendedLabel');
  },
  get compact() {
    return t('overlay.modes.compactLabel');
  },
  get minimal() {
    return t('overlay.modes.minimal');
  },
};
export const MODE_NAME = {
  get extended() {
    return t('overlay.modes.extended');
  },
  get compact() {
    return t('overlay.modes.compact');
  },
  get minimal() {
    return t('overlay.modes.minimal2');
  },
};
export const NEXT_MODE = { extended: 'compact', compact: 'minimal', minimal: 'extended' };
