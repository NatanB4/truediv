// F10: dialog before deleting captures (overlay/src/dashboard/captureDialog.js) and the path of the confirmed command
// to the engine (overlay/electron/engine-commands.cjs). Run: node --test tools/capture_dialog_test.mjs
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import { captureDialog, captureSpan, captureSummary, removedText, sessionDeleteText, sessionImagesText, undoText } from '../overlay/src/dashboard/captureDialog.js';
import { useActionLocks } from '../overlay/src/dashboard/useActionLocks.js';
import './session_delete_cases.mjs';
import { setLanguage } from '../overlay/src/i18n/index.js';

test('session deletion reads naturally with one or several maps in all three languages', (context) => {
  context.after(() => setLanguage('pt-BR'));
  for (const [locale, one, many] of [
    ['pt-BR', 'e o mapa dela', 'e os 2 mapas dela'],
    ['en', 'and its map', 'and its 2 maps'],
    ['ja', 'とその 1 マップ', 'とその 2 マップ'],
  ]) {
    setLanguage(locale);
    for (const [maps, expected] of [[1, one], [2, many]]) {
      const message = sessionDeleteText({ name: 'Farm', maps, captures: 0, crops: 0 });
      assert.ok(message.includes(expected), message);
    }
  }
});

test('empty session deletion only mentions removing maps when there are maps', (context) => {
  context.after(() => setLanguage('pt-BR'));
  for (const [locale, effect] of [
    ['pt-BR', 'Os mapas saem de todas as vistas e estatísticas.'],
    ['en', 'Its maps are removed from all views and statistics.'],
    ['ja', 'そのマップはすべての表示と統計から除外されます。'],
  ]) {
    setLanguage(locale);
    const preview = { name: 'Farm', captures: 0, crops: 0 };
    assert.ok(!sessionDeleteText({ ...preview, maps: 0 }).includes(effect));
    assert.ok(sessionDeleteText({ ...preview, maps: 1 }).includes(effect));
  }
});
import './capture_confirm_cases.mjs'; // the dialog in the real component (runs here so the package.json test list stays unchanged)

const TZ = 'America/Sao_Paulo';
const preview = (extra) => ({
  type: 'capture_preview',
  captures: 12,
  files: 24,
  runs: 5,
  sessions: 2,
  oldest: '2026-11-03T12:00:00+00:00',
  newest: '2026-11-20T18:30:00+00:00',
  protected: false,
  mark: 'marca',
  ...extra,
});

test('período no fuso do jogador: a meia-noite UTC ainda é o dia anterior em São Paulo', () => {
  assert.equal(captureSpan('2026-11-21T01:00:00+00:00', '2026-11-21T02:00:00+00:00', TZ), 'de 20/11/2026');
  assert.equal(captureSpan('2026-11-21T01:00:00+00:00', '2026-11-21T02:00:00+00:00', 'UTC'), 'de 21/11/2026');
  assert.equal(captureSpan('2026-11-03T12:00:00+00:00', '2026-11-20T18:30:00+00:00', TZ), 'de 03/11/2026 a 20/11/2026');
  assert.equal(captureSpan(null, null, TZ), '');
});

test('resumo: capturas (pares PNG+JSON), mapas, sessões e quando, no singular e no plural', () => {
  assert.equal(captureSummary(preview(), TZ), '12 capturas de 5 mapas em 2 sessões, de 03/11/2026 a 20/11/2026');
  assert.equal(
    captureSummary(preview({ captures: 1, runs: 1, sessions: 1, oldest: '2026-11-20T18:30:00Z', newest: '2026-11-20T18:30:00Z' }), TZ),
    '1 captura de 1 mapa em 1 sessão, de 20/11/2026',
  );
  assert.equal(captureSummary(preview({ runs: 0, sessions: 0 }), TZ), '12 capturas, de 03/11/2026 a 20/11/2026');
});

test('apagar tudo: avisa quando as capturas estão protegidas; confirma com captures_clear', () => {
  const plain = captureDialog(preview({ action: 'clear' }), TZ);
  assert.equal(
    plain.body,
    'Apagar 12 capturas de 5 mapas em 2 sessões, de 03/11/2026 a 20/11/2026? O histórico e o lucro não mudam. Não dá para desfazer.',
  );
  assert.equal(plain.warning, '');
  assert.equal(plain.action, 'Apagar 12 capturas');
  assert.equal(captureDialog(preview({ action: 'clear', captures: 1 }), TZ).action, 'Apagar 1 captura');
  assert.deepEqual(plain.confirm, { cmd: 'captures_clear', extra: { confirm: true, mark: 'marca' } });
  const guarded = captureDialog(preview({ action: 'clear', protected: true }), TZ);
  assert.equal(guarded.warning, 'Estas capturas estão protegidas. Elas servem para testar o leitor com imagens que ele nunca viu.');
});

test('capture deletion shows the preview count even when there are no screenshots', () => {
  const both = captureDialog(preview({ action: 'clear', captures: 1, previews: 2 }), TZ);
  assert.equal(both.action, 'Apagar 1 captura e 2 prévias de leitura');
  const onlyPreviews = captureDialog(preview({ action: 'clear', captures: 0, previews: 1, protected: true }), TZ);
  assert.equal(onlyPreviews.action, 'Apagar 1 prévia de leitura');
  assert.match(onlyPreviews.body, /^Apagar 1 prévia de leitura\?/);
  assert.equal(onlyPreviews.warning, '');
});

test('retenção e desligar a proteção: o texto diz o prazo e o confirmar reenvia com confirm', () => {
  const retention = captureDialog(preview({ action: 'retention', days: 7 }), TZ);
  assert.match(retention.body, /^Guardar só 7 dias apaga agora 12 capturas.* Não dá para desfazer\.$/);
  assert.deepEqual(retention.confirm, { cmd: 'data_retention_set', extra: { days: 7, confirm: true, mark: 'marca' } });
  const unprotect = captureDialog(preview({ action: 'unprotect', days: 14 }), TZ);
  assert.match(unprotect.body, /^Com a retenção de 14 dias, desligar a proteção apaga agora .* Não dá para desfazer\.$/);
  assert.equal(unprotect.warning, 'Elas servem para testar o leitor com imagens que ele nunca viu.');
  assert.equal(removedText(1), '1 captura apagada.');
  assert.equal(removedText(3), '3 capturas apagadas.');
  assert.deepEqual(unprotect.confirm, { cmd: 'capture_protect_set', extra: { on: false, confirm: true, mark: 'marca' } });
  assert.equal(captureDialog({ type: 'data_usage' }, TZ), null);
  assert.equal(captureDialog(preview({ action: 'outra' }), TZ), null);
  assert.equal(captureDialog(null, TZ), null);
});

test('o comando confirmado passa pela lista do Electron com todos os campos (senão o confirm some)', () => {
  const { checkCommand } = createRequire(import.meta.url)('../overlay/electron/engine-commands.cjs');
  for (const action of ['clear', 'retention', 'unprotect']) {
    const { cmd, extra } = captureDialog(preview({ action, days: 7 }), TZ).confirm;
    assert.deepEqual(checkCommand('dashboard', cmd, extra).message, { cmd, ...extra });
  }
});

test('excluir sessão: com a proteção, as capturas ficam e o texto diz isso', () => {
  assert.equal(
    sessionImagesText({ captures: 3, crops: 2, protected: false }),
    'Também saem 3 capturas da volta e 2 recortes de itens não lidos; essas imagens também servem de dado real para melhorar o leitor.',
  );
  assert.equal(
    sessionImagesText({ captures: 3, crops: 2, protected: true }),
    'Também saem 2 recortes de itens não lidos. As 3 capturas da volta ficam guardadas: a proteção das capturas está ligada.',
  );
  assert.equal(
    sessionImagesText({ captures: 1, crops: 0, protected: true }),
    'A captura da volta fica guardada: a proteção das capturas está ligada.',
  );
  assert.equal(sessionImagesText({ captures: 0, crops: 0, protected: true }), '');
  assert.equal(
    sessionImagesText({ captures: 2, crops: 0, protected: false }),
    'Também saem 2 capturas da volta; essas imagens também servem de dado real para melhorar o leitor.',
  );
});

test('desligar a proteção sem captura a sair: pergunta do mesmo jeito e não promete apagar nada', () => {
  const dialog = captureDialog(preview({ action: 'unprotect', days: 0, captures: 0, runs: 0, sessions: 0, oldest: null, newest: null }), TZ);
  assert.equal(dialog.body, 'Desligar a proteção das capturas? Nenhuma captura sai agora.');
  assert.equal(dialog.action, 'Desligar a proteção');
  assert.deepEqual(dialog.confirm, { cmd: 'capture_protect_set', extra: { on: false, confirm: true, mark: 'marca' } });
});

test('excluir sessão e estratégia: diz que não dá para desfazer, sem dizer que é impossível recuperar', () => {
  const undo = 'Não dá para desfazer. Só uma cópia de segurança de antes traria a sessão de volta.';
  const head = 'Excluir "S1" e os 2 mapas dela? Os mapas saem de todas as vistas e estatísticas.';
  assert.equal(sessionDeleteText({ name: 'S1', maps: 2, captures: null, crops: null }), `${head} Contando as imagens… ${undo}`);
  assert.equal(sessionDeleteText({ name: 'S1', maps: 2, captures: 0, crops: 0, protected: false }), `${head} ${undo}`);
  const asked = [];
  const guard = { blocked: () => false, hold() {} };
  const api = { command: () => assert.fail('sem o sim, nada sai') };
  useActionLocks({ api, flash() {}, ask: (text) => void asked.push(text), current: () => 1, guard }).deleteProfile(1);
  assert.deepEqual(asked, [`Remover esta estratégia? Os mapas já feitos mantêm o custo gravado. ${undoText('a estratégia')}`]);
});
