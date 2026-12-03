// F10: confirmação antes de apagar capturas da volta. O motor nunca apaga sem `confirm: true` e a marca da prévia: sem eles,
// responde `capture_preview` (o que sairia) e a tela mostra este texto. Funções puras, testadas em
// tools/capture_dialog_test.mjs.

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

// "de 03/11/2026 a 20/11/2026" (ou só "de 20/11/2026") no fuso do jogador; as datas chegam em UTC (ISO).
export function captureSpan(oldest, newest, timeZone) {
  if (!oldest || !newest) return '';
  const format = new Intl.DateTimeFormat('pt-BR', { day: '2-digit', month: '2-digit', year: 'numeric', timeZone });
  const [from, to] = [format.format(new Date(oldest)), format.format(new Date(newest))];
  return from === to ? `de ${from}` : `de ${from} a ${to}`;
}

// "12 capturas de 5 mapas em 2 sessões, de 03/11/2026 a 20/11/2026"
export function captureSummary(preview, timeZone) {
  const maps = preview.runs ? ` de ${plural(preview.runs, 'mapa', 'mapas')}` : '';
  const sessions = preview.sessions ? ` em ${plural(preview.sessions, 'sessão', 'sessões')}` : '';
  const span = captureSpan(preview.oldest, preview.newest, timeZone);
  return `${plural(preview.captures, 'captura', 'capturas')}${maps}${sessions}${span ? `, ${span}` : ''}`;
}

const BLIND = 'Elas servem para testar o leitor com imagens que ele nunca viu.';
const UNDO = 'Não dá para desfazer.';

// Texto do diálogo e o comando que confirma. `null` se a resposta não é uma prévia conhecida.
export function captureDialog(preview, timeZone) {
  if (!preview || preview.type !== 'capture_preview') return null;
  const what = captureSummary(preview, timeZone);
  const days = `${preview.days} dias`;
  const action = `Apagar ${plural(preview.captures, 'captura', 'capturas')}`; // o botão diz quanto apaga
  if (preview.action === 'clear') {
    return {
      title: 'Apagar as capturas guardadas',
      body: `Apagar ${what}? O histórico e o lucro não mudam. ${UNDO}`,
      warning: preview.protected ? `Estas capturas estão protegidas. ${BLIND}` : '',
      action,
      confirm: { cmd: 'captures_clear', extra: { confirm: true, mark: preview.mark } },
    };
  }
  if (preview.action === 'retention') {
    return {
      title: `Guardar as capturas por ${days}`,
      body: `Guardar só ${days} apaga agora ${what}. O histórico e o lucro não mudam. ${UNDO}`,
      warning: '',
      action,
      confirm: { cmd: 'data_retention_set', extra: { days: preview.days, confirm: true, mark: preview.mark } },
    };
  }
  if (preview.action === 'unprotect') {
    if (!preview.captures) {
      return {
        title: 'Desligar a proteção das capturas',
        body: 'Desligar a proteção das capturas? Nenhuma captura sai agora.',
        warning: BLIND,
        action: 'Desligar a proteção',
        confirm: { cmd: 'capture_protect_set', extra: { on: false, confirm: true, mark: preview.mark } },
      };
    }
    return {
      title: 'Desligar a proteção das capturas',
      body: `Com a retenção de ${days}, desligar a proteção apaga agora ${what}. ${UNDO}`,
      warning: BLIND,
      action,
      confirm: { cmd: 'capture_protect_set', extra: { on: false, confirm: true, mark: preview.mark } },
    };
  }
  return null;
}

// "3 capturas apagadas." depois de confirmar (a contagem é a da prévia).
export function removedText(captures) {
  return captures === 1 ? '1 captura apagada.' : `${captures} capturas apagadas.`;
}

// Parte das imagens na confirmação de excluir uma sessão (SessionsPanel).
export function sessionImagesText(preview) {
  if (!preview.captures && !preview.crops) return '';
  const crops = plural(preview.crops, 'recorte', 'recortes');
  const captures = plural(preview.captures, 'captura', 'capturas');
  if (preview.protected) {
    const gone = preview.crops ? `Também saem ${crops} de itens não lidos.` : '';
    const kept = !preview.captures
      ? ''
      : preview.captures === 1
        ? 'A captura da volta fica guardada: a proteção das capturas está ligada.'
        : `As ${preview.captures} capturas da volta ficam guardadas: a proteção das capturas está ligada.`;
    return [gone, kept].filter(Boolean).join(' ');
  }
  const parts = [preview.captures && `${captures} da volta`, preview.crops && `${crops} de itens não lidos`].filter(Boolean);
  return `Também saem ${parts.join(' e ')}; essas imagens também servem de dado real para melhorar o leitor.`;
}

// Não há desfazer. A cópia do dia (motor, fora do mapa) pode ter o que saiu, mas nenhuma é feita na hora de excluir: por
// isso o condicional. As imagens não entram nas cópias.
export const undoText = (what) => `${UNDO} Só uma cópia de segurança de antes traria ${what} de volta.`;

// Confirmação de excluir uma sessão (SessionsPanel); as contagens são `null` até o motor responder.
export function sessionDeleteText(preview) {
  const what = preview.maps ? ` e os ${plural(preview.maps, 'mapa', 'mapas')} dela` : '';
  const images = preview.captures == null ? 'Contando as imagens…' : sessionImagesText(preview);
  const parts = [`Excluir "${preview.name}"${what}? Os mapas saem de todas as vistas e estatísticas.`, images, undoText('a sessão')];
  return parts.filter(Boolean).join(' ');
}
