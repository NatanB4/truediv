import { t } from '../../i18n/index.js';
// Monitor corners and equivalent positions in the live preview (Storybook DS v1.2.0).
export const CORNERS = [
  {
    id: 'top-left',
    get label() {
      return t('settings.corners.topLeft');
    },
    pos: 'top-2 left-2',
    previewPos: 'top-4 left-4',
    gifPos: 'top-0 left-0',
    origin: 'top left',
  },
  {
    id: 'top-right',
    get label() {
      return t('settings.corners.topRight');
    },
    pos: 'top-2 right-2',
    previewPos: 'top-4 right-4',
    gifPos: 'top-0 right-0',
    origin: 'top right',
  },
  {
    id: 'center',
    get label() {
      return t('settings.corners.centered');
    },
    pos: 'top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2',
    previewPos: 'top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2',
    gifPos: 'top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2',
    origin: 'center',
  },
  {
    id: 'bottom-left',
    get label() {
      return t('settings.corners.bottomLeft');
    },
    pos: 'bottom-2 left-2',
    previewPos: 'bottom-4 left-4',
    gifPos: 'bottom-0 left-0',
    origin: 'bottom left',
  },
  {
    id: 'bottom-right',
    get label() {
      return t('settings.corners.bottomRight');
    },
    pos: 'bottom-2 right-2',
    previewPos: 'bottom-4 right-4',
    gifPos: 'bottom-0 right-0',
    origin: 'bottom right',
  },
];

export function findCorner(id) {
  return CORNERS.find((c) => c.id === id) || CORNERS[1];
}
