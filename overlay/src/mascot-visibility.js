import { t } from './i18n/index.js';

export const MASCOT_MODES = ['guide', 'on', 'off'];

export function guideSessionReady({ guideSessionId }, sessionId) {
  return guideSessionId == null || sessionId === guideSessionId;
}

export function mascotStatus(settings, sessionId) {
  const { mascotMode, guide, mascotFirstSessionEnded } = settings;
  const firstSessionId = settings.mascotFirstSessionId ?? settings.guideSessionId;
  const inFirstSession = !mascotFirstSessionEnded && (firstSessionId == null || sessionId === firstSessionId);
  const allowed = mascotMode === 'on' || (mascotMode === 'guide' && guide !== 'done' && inFirstSession);
  if (!allowed) return 'hidden';
  return sessionId != null && settings.mascotSilencedSession === sessionId ? 'silenced' : 'visible';
}

export function mascotVisible(settings, sessionId) {
  return mascotStatus(settings, sessionId) === 'visible';
}

export function setMascotMode(settings, mode, sessionId) {
  settings.mascotMode = mode;
  if (mascotStatus(settings, sessionId) === 'silenced') settings.mascotSilencedSession = null;
}

export function mascotVisibilityHelp(settings, sessionId) {
  if (mascotStatus(settings, sessionId) === 'silenced') return t('mascot.visibility.silenced');
  if (settings.mascotMode === 'on') return t('mascot.visibility.on');
  if (settings.mascotMode === 'off') return t('mascot.visibility.off');
  if (settings.guide === 'done') return t('mascot.visibility.guideDone');
  if (settings.mascotFirstSessionEnded) return t('mascot.visibility.firstSessionEnded');
  return t('mascot.visibility.guide');
}
