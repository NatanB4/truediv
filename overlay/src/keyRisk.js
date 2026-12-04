import { t } from './i18n/index.js';
// Aviso da tecla automática do inventário: um texto só, em todo lugar da tela que pede ou mostra essa tecla (Configurações e
// verificação ao abrir). Diz o que pode acontecer, nunca o que vai acontecer.
export const keyRiskText = () => t('settings.inventoryKey.warningGggSRulesDoAllow');
// Na caixa de confirmação, junto da conferência da tecla.
export const keyRiskAcknowledgement = () => t('settings.inventoryKey.iReadWarningAboveAcceptRisk');
