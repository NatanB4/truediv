import { t } from './i18n/index.js';
// Automatic inventory key warning: one text throughout the UI wherever it asks for or displays the key (Settings and
// startup check). It says what could happen, never what will happen.
export const keyRiskText = () => t('settings.inventoryKey.warningGggSRulesDoAllow');
// In the confirmation box, beside the key check.
export const keyRiskAcknowledgement = () => t('settings.inventoryKey.iReadWarningAboveAcceptRisk');
