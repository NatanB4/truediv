import { date, list, number } from '../format.js';
import { isSingular, t } from '../i18n/index.js';
// F10: confirmação antes de apagar capturas da volta. O motor nunca apaga sem `confirm: true` e a marca da prévia: sem eles,
// responde `capture_preview` (o que sairia) e a tela mostra este texto. Funções puras, testadas em
// tools/capture_dialog_test.mjs.

const plural = (n, one, many) => `${number(n)} ${isSingular(n) ? one : many}`;

// "de 03/11/2026 a 20/11/2026" (ou só "de 20/11/2026") no fuso do jogador; as datas chegam em UTC (ISO).
export function captureSpan(oldest, newest, timeZone) {
  if (!oldest || !newest) return '';
  const options = { day: '2-digit', month: '2-digit', year: 'numeric', timeZone };
  const [from, to] = [date(oldest, options), date(newest, options)];
  return from === to ? t('common.date.from', { from }) : t('common.date.range', { from, to });
}

// "12 capturas de 5 mapas em 2 sessões, de 03/11/2026 a 20/11/2026"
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

// Texto do diálogo e o comando que confirma. `null` se a resposta não é uma prévia conhecida.
export function captureDialog(preview, timeZone) {
  if (!preview || preview.type !== 'capture_preview') return null;
  const what = captureSummary(preview, timeZone);
  const days = t('common.days', { days: preview.days });
  const action = t('dashboard.captureDialog.deleteCount', { value1: plural(preview.captures, t('common.capture'), t('common.captures')) }); // o botão diz quanto apaga
  if (preview.action === 'clear') {
    return {
      title: t('dashboard.captureDialog.deleteSavedCaptures'),
      body: t('dashboard.captureDialog.deleteHistoryProfitStaySame', { what, UNDO: undo() }),
      warning: preview.protected ? t('dashboard.captureDialog.capturesProtected', { BLIND: blind() }) : '',
      action,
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

// "3 capturas apagadas." depois de confirmar (a contagem é a da prévia).
export function removedText(captures) {
  return isSingular(captures) ? t('dashboard.captureDialog.captureDeleted') : t('dashboard.captureDialog.capturesDeleted', { captures });
}

// Parte das imagens na confirmação de excluir uma sessão (SessionsPanel).
export function sessionImagesText(preview) {
  if (!preview.captures && !preview.crops) return '';
  const crops = plural(preview.crops, t('common.crop'), t('common.crops'));
  const captures = plural(preview.captures, t('common.capture'), t('common.captures'));
  if (preview.protected) {
    const gone = preview.crops ? t('dashboard.captureDialog.alsoDeletesUnreadItems', { crops }) : '';
    const kept = !preview.captures
      ? ''
      : preview.captures === 1
        ? t('dashboard.captureDialog.returnCaptureKeptBecauseCaptureProtection')
        : t('dashboard.captureDialog.allReturnCapturesKeptBecauseCapture', { captures: preview.captures });
    return [gone, kept].filter(Boolean).join(' ');
  }
  const parts = [
    preview.captures && t('dashboard.captureDialog.returns', { captures }),
    preview.crops && t('dashboard.captureDialog.unreadItems', { crops }),
  ].filter(Boolean);
  return t('dashboard.captureDialog.alsoRemovesImagesAlsoProvideReal', { value1: list(parts) });
}

// Não há desfazer. A cópia do dia (motor, fora do mapa) pode ter o que saiu, mas nenhuma é feita na hora de excluir: por
// isso o condicional. As imagens não entram nas cópias.
export const undoText = (what) => t('dashboard.captureDialog.earlierBackupWouldRecover', { UNDO: undo(), what });

// Confirmação de excluir uma sessão (SessionsPanel); as contagens são `null` até o motor responder.
export function sessionDeleteText(preview) {
  const what = preview.maps ? t('dashboard.captureDialog.andItsMaps', { maps: t('common.count.maps', { count: preview.maps }) }) : '';
  const images = preview.captures == null ? t('dashboard.captureDialog.countingImages') : sessionImagesText(preview);
  const parts = [
    t('dashboard.captureDialog.deleteMapsRemovedAllViewsStatistics', { name: preview.name, what }),
    images,
    undoText(t('dashboard.captureDialog.session2')),
  ];
  return parts.filter(Boolean).join(' ');
}
