import { date, list, number } from '../format.js';
import { isSingular, t } from '../i18n/index.js';
// F10: confirmation before deleting return captures. The engine never deletes without `confirm: true` and the preview marker: without them,
// it returns `capture_preview` (what would be removed) and the UI shows this text. Pure functions, tested in
// tools/capture_dialog_test.mjs.

const plural = (n, one, many) => `${number(n)} ${isSingular(n) ? one : many}`;

// "from 03/11/2026 to 20/11/2026" (or just "from 20/11/2026") in the player's time zone; dates arrive in UTC (ISO).
export function captureSpan(oldest, newest, timeZone) {
  if (!oldest || !newest) return '';
  const options = { day: '2-digit', month: '2-digit', year: 'numeric', timeZone };
  const [from, to] = [date(oldest, options), date(newest, options)];
  return from === to ? t('common.date.from', { from }) : t('common.date.range', { from, to });
}

// "12 captures from 5 maps in 2 sessions, from 03/11/2026 to 20/11/2026"
export function captureSummary(preview, timeZone) {
  const maps = preview.runs ? t('dashboard.captureDialog.fromMaps', { maps: t('common.count.maps', { count: preview.runs }) }) : '';
  const sessions = preview.sessions
    ? t('dashboard.captureDialog.inSessions', {
        sessions: plural(preview.sessions, t('dashboard.captureDialog.session'), t('dashboard.captureDialog.sessions')),
      })
    : '';
  const span = captureSpan(preview.oldest, preview.newest, timeZone);
  return `${plural(preview.captures, t('common.capture'), t('common.captures'))}${maps}${sessions}${span ? `, ${span}` : ''}`;
}

const blind = () => t('dashboard.captureDialog.theyUsedTestReaderImagesNever');
const undo = () => t('dashboard.captureDialog.cannotBeUndone');

// Dialog text and the command that confirms it. `null` if the response is not a known preview.
export function captureDialog(preview, timeZone) {
  if (!preview || preview.type !== 'capture_preview') return null;
  const what = captureSummary(preview, timeZone);
  const days = t('common.days', { days: preview.days });
  const action = t('dashboard.captureDialog.deleteCount', { value1: plural(preview.captures, t('common.capture'), t('common.captures')) }); // the button says how much will be deleted
  if (preview.action === 'clear') {
    const previews = preview.previews && t('dashboard.dataSection.previewCount', { count: preview.previews });
    const targets = (captures) => list([preview.captures && captures, previews].filter(Boolean)) || captures;
    return {
      title: t('dashboard.captureDialog.deleteSavedCaptures'),
      body: t('dashboard.captureDialog.deleteHistoryProfitStaySame', { what: targets(what), UNDO: undo() }),
      warning: preview.protected && preview.captures ? t('dashboard.captureDialog.capturesProtected', { BLIND: blind() }) : '',
      action: t('dashboard.captureDialog.deleteCount', { value1: targets(plural(preview.captures, t('common.capture'), t('common.captures'))) }),
      confirm: { cmd: 'captures_clear', extra: { confirm: true, mark: preview.mark } },
    };
  }
  if (preview.action === 'retention') {
    return {
      title: t('dashboard.captureDialog.keepCaptures', { days }),
      body: t('dashboard.captureDialog.keepingDeletesNowHistoryProfitStay', { days, what, UNDO: undo() }),
      warning: '',
      action,
      confirm: { cmd: 'data_retention_set', extra: { days: preview.days, confirm: true, mark: preview.mark } },
    };
  }
  if (preview.action === 'unprotect') {
    if (!preview.captures) {
      return {
        title: t('dashboard.captureDialog.turnOffCaptureProtection'),
        body: t('dashboard.captureDialog.turnOffCaptureProtectionCapturesBe'),
        warning: blind(),
        action: t('dashboard.captureDialog.turnOffProtection'),
        confirm: { cmd: 'capture_protect_set', extra: { on: false, confirm: true, mark: preview.mark } },
      };
    }
    return {
      title: t('dashboard.captureDialog.turnOffCaptureProtection'),
      body: t('dashboard.captureDialog.retentionTurningOffProtectionDeletesNow', { days, what, UNDO: undo() }),
      warning: blind(),
      action,
      confirm: { cmd: 'capture_protect_set', extra: { on: false, confirm: true, mark: preview.mark } },
    };
  }
  return null;
}

// "3 captures deleted." after confirmation (the count comes from the preview).
export function removedText(captures) {
  return isSingular(captures) ? t('dashboard.captureDialog.captureDeleted') : t('dashboard.captureDialog.capturesDeleted', { captures });
}

// The image section of the session deletion confirmation (SessionsPanel).
export function sessionImagesText(preview) {
  const records = !preview.previews
    ? ''
    : isSingular(preview.previews)
      ? t('dashboard.captureDialog.readingPreviewDeleted')
      : t('dashboard.captureDialog.readingPreviewsDeleted', { count: preview.previews });
  if (!preview.captures && !preview.crops) return records;
  const crops = plural(preview.crops, t('common.crop'), t('common.crops'));
  const captures = plural(preview.captures, t('common.capture'), t('common.captures'));
  if (preview.protected) {
    const gone = preview.crops ? t('dashboard.captureDialog.alsoDeletesUnreadItems', { crops }) : '';
    const kept = !preview.captures
      ? ''
      : preview.captures === 1
        ? t('dashboard.captureDialog.returnCaptureKeptBecauseCaptureProtection')
        : t('dashboard.captureDialog.allReturnCapturesKeptBecauseCapture', { captures: preview.captures });
    return [gone, records, kept].filter(Boolean).join(' ');
  }
  const parts = [
    preview.captures && t('dashboard.captureDialog.returns', { captures }),
    preview.crops && t('dashboard.captureDialog.unreadItems', { crops }),
  ].filter(Boolean);
  return [t('dashboard.captureDialog.alsoRemovesImagesAlsoProvideReal', { value1: list(parts) }), records].filter(Boolean).join(' ');
}

// There is no undo. The day's backup (engine, outside the map) could contain what was removed, but none is made when deleting: hence
// the conditional wording. Images are excluded from backups.
export const undoText = (what) => t('dashboard.captureDialog.earlierBackupWouldRecover', { UNDO: undo(), what });

// Session deletion confirmation (SessionsPanel); counts are `null` until the engine responds.
export function sessionDeleteText(preview) {
  const what =
    preview.maps === 1
      ? t('dashboard.captureDialog.andItsMap')
      : preview.maps
        ? t('dashboard.captureDialog.andItsMaps', { maps: t('common.count.maps', { count: preview.maps }) })
        : '';
  const images = preview.captures == null ? t('dashboard.captureDialog.countingImages') : sessionImagesText(preview);
  const parts = [
    t('dashboard.captureDialog.deleteSessionQuestion', { name: preview.name, what }),
    preview.maps ? t('dashboard.captureDialog.mapsRemovedFromViewsAndStatistics') : '',
    images,
    undoText(t('dashboard.captureDialog.session2')),
  ];
  return parts.filter(Boolean).join(' ');
}
