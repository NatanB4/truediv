import { t } from '../i18n/index.js';
// Opções e rótulos dos ajustes visuais do overlay: uma fonte só para o painel do próprio overlay (OverlayControls.vue) e
// para as Configurações da dashboard (settings/OverlayControlsV12.vue, VisualSection.vue e MascotSection.vue).
import { OUTLINE_BELOW } from '../settings.js';

export const THEMES = [
  {
    id: 'black',
    get name() {
      return t('overlay.settings.graphite');
    },
    swatch: '#09090b',
  },
  {
    id: 'original',
    get name() {
      return t('overlay.settings.blueTint');
    },
    swatch: '#0c1018',
  },
];
export const MOTIONS = [
  {
    id: 'full',
    get name() {
      return t('overlay.settings.full');
    },
    get desc() {
      return t('overlay.settings.transitions');
    },
  },
  {
    id: 'reduced',
    get name() {
      return t('overlay.settings.reduced');
    },
    get desc() {
      return t('overlay.settings.animations');
    },
    get help() {
      return t('overlay.settings.reducedGlowShakingAnimatedCountingSame');
    },
  },
];
export const LABELS = {
  get mode() {
    return t('overlay.settings.overlayMode');
  },
  get theme() {
    return t('overlay.settings.overlayBackground');
  },
  get motion() {
    return t('overlay.settings.motion');
  },
  get opacity() {
    return t('overlay.settings.opacity');
  },
  get outline() {
    return t('overlay.settings.belowTextGetsAutomaticOutline', { value1: Math.round(OUTLINE_BELOW * 100) });
  },
  get font() {
    return t('overlay.settings.fontSize');
  },
  get position() {
    return t('overlay.settings.monitorPosition');
  },
  get positionHelp() {
    return t('overlay.settings.movesOverlayCornerCurrentMonitorAlso');
  },
  get sound() {
    return t('settings.mascot.sound');
  },
  get soundHelp() {
    return t('settings.mascot.soundHelp');
  },
  get volume() {
    return t('common.volume');
  },
};
