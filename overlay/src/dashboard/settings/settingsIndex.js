import { t } from '../../i18n/index.js';
import { languageRegistry } from '../../i18n/languages.js';
// Pure index of searchable settings and sections (no Vue or DOM).
// Tested in tools/dashboard_interactions_test.mjs.
const GROUPS = {
  appearance: 'settings.groups.appearance',
  operation: 'settings.groups.operation',
  system: 'settings.groups.system',
};

export const SECTIONS = [
  {
    id: 'visual',
    group: 'appearance',
    get label() {
      return t('settings.search.overlayAppearance');
    },
    get subtitle() {
      return t('settings.search.displayModeThemeOpacityFontScale');
    },
    icon: 'colors-swatch',
    get keywords() {
      return t('settings.search.overlayAppearanceModeExtendedCompactMinimal');
    },
  },
  {
    id: 'mascot',
    group: 'appearance',
    get label() {
      return t('settings.mascot.title');
    },
    get subtitle() {
      return t('settings.mascot.summary');
    },
    icon: 'sparkles',
    get keywords() {
      return t('settings.mascot.search');
    },
  },
  {
    id: 'capture',
    group: 'operation',
    get label() {
      return t('settings.search.captureGame');
    },
    get subtitle() {
      return t('settings.search.pathExileClientTxtConfiguredInventory');
    },
    icon: 'camera',
    get keywords() {
      return t('settings.search.captureGameClientTxtLogInventory');
    },
  },
  {
    id: 'prices',
    group: 'operation',
    get label() {
      return t('settings.search.pricesQuotes');
    },
    get subtitle() {
      return t('settings.search.priceSourcePoeNinjaCommunityCache');
    },
    icon: 'coins',
    get keywords() {
      return t('settings.search.pricesQuotesPoeNinjaCommunityUpdate');
    },
  },
  {
    id: 'sessions',
    group: 'operation',
    get label() {
      return t('dashboard.sessionsPanel.sessions2');
    },
    get subtitle() {
      return t('settings.search.sessionHistoryHideoutPauseWhatHappens');
    },
    icon: 'clock',
    get keywords() {
      return t('settings.search.sessionsSessionHideoutPauseLaunchContinue');
    },
  },
  {
    id: 'privacy',
    group: 'system',
    get label() {
      return t('dashboard.privacySection.privacy');
    },
    get subtitle() {
      return t('settings.search.optionalAnonymousSendingLabeledCropsImprove');
    },
    icon: 'shield',
    get keywords() {
      return t('settings.search.privacySendingCropLabelConsentAnonymous');
    },
  },
  {
    id: 'backups',
    group: 'system',
    get label() {
      return t('settings.search.backups');
    },
    get subtitle() {
      return t('settings.search.localSqliteDatabaseBackupsSafeRestoration');
    },
    icon: 'archive',
    get keywords() {
      return t('settings.search.copiesSafetyBackupDatabaseSqliteRestore');
    },
  },
  {
    id: 'data',
    group: 'system',
    get label() {
      return t('settings.search.dataDiagnostics');
    },
    get subtitle() {
      return t('settings.search.diskSpaceCaptureRetentionLocalProblem');
    },
    icon: 'database',
    get keywords() {
      return t('settings.search.dataDiagnosticsDiskRetentionCapturesReport');
    },
  },
];

export const SETTING_INDEX = [
  {
    id: 'language',
    sectionId: 'visual',
    get label() {
      return t('settings.language.label');
    },
    get keywords() {
      const languages = languageRegistry.map(({ nativeName }) => nativeName.replace(/[()]/g, '')).join(' ');
      return t('settings.language.search', { languages });
    },
  },
  {
    id: 'visual-preview',
    sectionId: 'visual',
    get label() {
      return t('settings.search.overlayPreviewSampleData');
    },
    get keywords() {
      return t('settings.search.previewOverlayAppearanceLive');
    },
  },
  {
    id: 'visual-mode',
    sectionId: 'visual',
    get label() {
      return t('settings.search.overlayModeExtendedCompactMinimal');
    },
    get keywords() {
      return t('settings.search.modeExtendedCompactMinimalBarLayout');
    },
  },
  {
    id: 'visual-theme',
    sectionId: 'visual',
    get label() {
      return t('settings.search.overlayBackgroundGraphiteBlueTint');
    },
    get keywords() {
      return t('settings.search.backgroundThemeColorGraphiteBlackBlue');
    },
  },
  {
    id: 'visual-motion',
    sectionId: 'visual',
    get label() {
      return t('settings.search.motionAnimations');
    },
    get keywords() {
      return t('settings.search.motionAnimationReducedFullTransitionsAccessibility');
    },
  },
  {
    id: 'visual-opacity',
    sectionId: 'visual',
    get label() {
      return t('settings.search.opacityAutomaticOutline');
    },
    get keywords() {
      return t('settings.search.opacityTransparencyOutlineReadability');
    },
  },
  {
    id: 'visual-font',
    sectionId: 'visual',
    get label() {
      return t('settings.search.overlayFontSize');
    },
    get keywords() {
      return t('settings.search.sizeFontTextScalePxPercentage');
    },
  },
  {
    id: 'visual-position',
    sectionId: 'visual',
    get label() {
      return t('settings.search.overlayPositionMonitor');
    },
    get keywords() {
      return t('settings.search.positionScreenMonitorCornerTopBottom');
    },
  },
  {
    id: 'visual-loot-tip',
    sectionId: 'visual',
    get label() {
      return t('settings.search.overlayLootTip');
    },
    get keywords() {
      return t('settings.search.tipLootShowVisible');
    },
  },
  {
    id: 'visual-window',
    sectionId: 'visual',
    get label() {
      return t('settings.search.windowShowOverlay');
    },
    get keywords() {
      return t('settings.search.windowShowOverlayBringScreenMinimized');
    },
  },
  {
    id: 'mascot-show',
    sectionId: 'mascot',
    get label() {
      return t('settings.mascot.visibilitySearchLabel');
    },
    get keywords() {
      return t('settings.mascot.visibilitySearch');
    },
  },
  {
    id: 'mascot-sound',
    sectionId: 'mascot',
    get label() {
      return t('settings.mascot.soundSearchLabel');
    },
    get keywords() {
      return t('settings.mascot.soundSearch');
    },
  },
  {
    id: 'mascot-cells',
    sectionId: 'mascot',
    get label() {
      return t('settings.mascot.inventorySearchLabel');
    },
    get keywords() {
      return t('settings.mascot.inventorySearch');
    },
  },
  {
    id: 'mascot-guide',
    sectionId: 'mascot',
    get label() {
      return t('settings.mascot.guideSearchLabel');
    },
    get keywords() {
      return t('settings.mascot.guideSearch');
    },
  },
  {
    id: 'ui-sound',
    sectionId: 'visual',
    get label() {
      return t('settings.search.interfaceSoundsVolume');
    },
    get keywords() {
      return t('settings.search.soundAudioVolumeClickInterfaceSilence');
    },
  },
  {
    id: 'capture-log',
    sectionId: 'capture',
    get label() {
      return t('settings.search.pathGameSClientTxt');
    },
    get keywords() {
      return t('settings.search.clientTxtLogPathFolderPoe2');
    },
  },
  {
    id: 'capture-key',
    sectionId: 'capture',
    get label() {
      return t('settings.search.inventoryKey');
    },
    get keywords() {
      return t('settings.search.keyShortcutInventoryOpenConfirmSave');
    },
  },
  {
    id: 'prices-source',
    sectionId: 'prices',
    get label() {
      return t('settings.search.priceSourcePoeNinjaCommunity');
    },
    get keywords() {
      return t('settings.search.sourcePriceQuotePoeNinjaCommunity');
    },
  },
  {
    id: 'prices-status',
    sectionId: 'prices',
    get label() {
      return t('settings.search.priceStatusUpdates');
    },
    get keywords() {
      return `${t('settings.search.updatePricesCacheDateCategoriesLeague')} ${t('settings.search.pricesQuotesPoeNinjaCommunityUpdate')}`;
    },
  },
  {
    id: 'sessions-pause',
    sectionId: 'sessions',
    get label() {
      return t('settings.search.pauseTimeHideout');
    },
    get keywords() {
      return t('settings.search.pauseHideoutIdleTimeDivH');
    },
  },
  {
    id: 'sessions-list',
    sectionId: 'sessions',
    get label() {
      return t('settings.search.sessionsLaunchBehavior');
    },
    get keywords() {
      return t('settings.search.sessionsLaunchContinueNewHistoryReceipt');
    },
  },
  {
    id: 'privacy-upload',
    sectionId: 'privacy',
    get label() {
      return t('settings.search.anonymousSendingLabeledCrops');
    },
    get keywords() {
      return t('settings.search.privacySendingCropLabelConsent');
    },
  },
  {
    id: 'backups-list',
    sectionId: 'backups',
    get label() {
      return t('settings.search.databaseBackups');
    },
    get keywords() {
      return t('settings.search.backupCopySafetySqliteRestoreCreate');
    },
  },
  {
    id: 'data-support',
    sectionId: 'data',
    get label() {
      return t('settings.search.reportProblemDataSupport');
    },
    get keywords() {
      return t('settings.search.reportProblemZipSupportDiagnostics');
    },
  },
  {
    id: 'data-retention',
    sectionId: 'data',
    get label() {
      return t('settings.search.captureRetentionLocalReport');
    },
    get keywords() {
      return t('settings.search.dataDiskRetentionCapturesDeleteReport');
    },
  },
];

const SECTION_MAP = Object.fromEntries(SECTIONS.map((s) => [s.id, s]));

export function normalizeQuery(value) {
  return String(value ?? '')
    .trim()
    .toLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '');
}

export function resolveSectionId(id) {
  return typeof id === 'string' && SECTION_MAP[id] ? id : SECTIONS[0].id;
}

export function sectionById(id) {
  return SECTION_MAP[resolveSectionId(id)];
}

export function groupedSections() {
  return Object.entries(GROUPS).map(([id, key]) => ({
    group: t(key),
    items: SECTIONS.filter((section) => section.group === id),
  }));
}

export function searchSettings(query) {
  const normalized = normalizeQuery(query);
  if (!normalized) return [];
  const terms = normalized.split(/\s+/);
  return SETTING_INDEX.filter((entry) => {
    const section = SECTION_MAP[entry.sectionId];
    const haystack = normalizeQuery(`${entry.label} ${entry.keywords} ${section?.label || ''} ${section ? t(GROUPS[section.group]) : ''}`);
    return terms.every((term) => haystack.includes(term));
  }).map((entry) => ({
    ...entry,
    section: SECTION_MAP[entry.sectionId],
  }));
}
