// Text while waiting for game focus on return (overlay/src/capture.js). Run: node --test tools/capture_view_test.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { captureAlert, captureView, reasonOf, REASONS } from '../overlay/src/capture.js';
import { setLanguage } from '../overlay/src/i18n/index.js';
import { reactionCandidates } from '../overlay/src/mascot-reactions.js';
import { useOverlayPointer } from '../overlay/src/useOverlayPointer.js';
import './overlay_pointer_cases.mjs'; // overlay mouse behavior (runs here so the package.json test list stays unchanged)
import './overlay_pointer_late.mjs';

test('new item art stays visible as a capture warning before and during the next map', (context) => {
  context.after(() => setLanguage('pt-BR'));
  for (const [locale, hideout] of [
    ['pt-BR', 'Refúgio'],
    ['en', 'Hideout'],
    ['ja', '隠れ家'],
  ]) {
    setLanguage(locale);
    const reason = 'item_art_reload';
    for (const phase of ['pending', 'map']) {
      const capture = { phase, reason };
      const view = captureView(capture);
      assert.equal(view.text, reasonOf(capture).what);
      assert.ok(view.action.includes(hideout));
      assert.ok(view.short.includes(hideout));
      assert.equal(captureAlert(capture), true);
    }
  }
});

test('um mapa retomado após reiniciar explica por que a base está indisponível, sem pedir para ler no Refúgio', () => {
  const view = captureView({ phase: 'map', reason: 'base_lost_on_restart', base_at: null });
  assert.match(view.text, /Base indisponível após reiniciar/);
  assert.equal(view.action, undefined);
});

test('volta esperando o foco do jogo: em andamento, com o que fazer', () => {
  const view = captureView({ phase: 'waiting', reason: 'game_unfocused', return_pending: true });
  assert.equal(view.text, 'A volta espera o jogo');
  assert.equal(view.short, 'Esperando o jogo');
  assert.equal(view.tone, 'busy');
  assert.equal(view.action, 'volte ao PoE 2 para ler');
  assert.match(view.detail, /Nenhuma tecla/);
});

test('an unclassified transition explains why the map is pending in each language', (context) => {
  context.after(() => setLanguage('pt-BR'));
  for (const [locale, expected] of [
    ['pt-BR', 'Área não classificada'],
    ['en', 'Unclassified area'],
    ['ja', '未分類のエリア'],
  ]) {
    setLanguage(locale);
    const capture = { phase: 'pending', reason: 'unclassified_transition', return_pending: true };
    const view = captureView(capture);
    assert.equal(view.short, expected);
    assert.notEqual(view.detail, view.text);
    assert.equal(view.action, undefined);
    assert.equal(captureAlert(capture), true);
  }
});

test('the first reading after a resumed map explains the missing baseline in each language', (context) => {
  context.after(() => setLanguage('pt-BR'));
  for (const [locale, expected] of [
    ['pt-BR', /a base ficou indisponível após reiniciar o TrueDiv/],
    ['en', /the baseline was unavailable after TrueDiv restarted/],
    ['ja', /TrueDiv の再起動後に基準を利用できなかった/],
  ]) {
    setLanguage(locale);
    const view = captureView({ phase: 'base', reason: 'base_lost_on_restart' });
    assert.equal(view.tone, 'warn');
    assert.match(view.detail, expected);
  }
});

test('a relog return waits for the same map to confirm the character in each language', (context) => {
  context.after(() => setLanguage('pt-BR'));
  for (const [locale, title, confirmation] of [
    ['pt-BR', 'Volta aguardando o mesmo mapa', /mesma instância do mapa para confirmar o personagem/],
    ['en', 'Return waiting for the same map', /same map instance to confirm the character/],
    ['ja', '同じマップへの再入場を待機中', /同じマップインスタンスに再入場してキャラクターを確認/],
  ]) {
    setLanguage(locale);
    const capture = { phase: 'pending', reason: 'relog_return', return_pending: true };
    const view = captureView(capture);
    assert.deepEqual(REASONS.relog_return, [title, view.detail]);
    assert.equal(view.short, title);
    assert.match(view.detail, confirmation);
    assert.equal(view.action, undefined);
    assert.equal(captureAlert(capture), true);
  }
});

test('an unconfirmed held return makes no promise or request for another reading', (context) => {
  context.after(() => setLanguage('pt-BR'));
  for (const [locale, title] of [
    ['pt-BR', 'Itens da volta não confirmados'],
    ['en', 'Return items unconfirmed'],
    ['ja', '帰還時のアイテムは未確認'],
  ]) {
    setLanguage(locale);
    const capture = { phase: 'pending', reason: 'return_unproven', return_pending: true };
    const view = captureView(capture);
    assert.equal(view.short, title);
    assert.equal(view.text, title);
    assert.ok(view.detail && !view.detail.includes(title));
    assert.equal(view.action, undefined);
    assert.equal(captureAlert(capture), true);
  }
});

for (const [locale, title, noBase, lostOnRestart] of [
  ['pt-BR', 'Volta sem base', /faltou uma leitura válida do inventário antes do mapa/, /a base ficou indisponível após reiniciar o TrueDiv/],
  ['en', 'Return without a baseline', /no valid inventory capture was made before the map/, /the baseline was unavailable after TrueDiv restarted/],
  ['ja', '帰還時の読み取りに必要な基準がありません', /マップに入る前の有効なインベントリ読み取りがありません/, /TrueDiv の再起動後に基準を利用できなかった/],
]) {
  test(`a held return explains a missing baseline with no recovery action (${locale})`, (context) => {
    context.after(() => setLanguage('pt-BR'));
    setLanguage(locale);
    for (const [missing_base, expected] of [['no_base', noBase], ['base_lost_on_restart', lostOnRestart]]) {
      const view = captureView({ phase: 'pending', reason: 'return_unproven', return_pending: true, missing_base });
      assert.match(view.detail, expected);
      assert.equal(view.text, title);
      assert.equal(view.short, title);
      assert.equal(view.action, undefined);
    }
  });
}

test('an abandoned relog explains the different map and how to confirm a future return', (context) => {
  context.after(() => setLanguage('pt-BR'));
  for (const [locale, cause, hint] of [
    ['pt-BR', /Volta sem confirmação após entrar em outro mapa/, /volte à mesma instância do mapa antes de entrar em outro/],
    ['en', /Return unconfirmed after entering another map/, /re-enter the same map instance before entering another map/],
    ['ja', /別のマップに入場したため帰還時のアイテムを確認できませんでした/, /別のマップに入場する前に同じマップインスタンスに再入場/],
  ]) {
    setLanguage(locale);
    for (const phase of ['map', 'failed']) {
      const capture = { phase, reason: 'relog_abandoned' };
      const view = captureView(capture);
      assert.match(view.short, cause);
      assert.match(view.detail, cause);
      assert.match(view.detail, hint);
      assert.match(view.action, hint);
      assert.equal(captureAlert(capture), true);
    }
  }
});

test('espera cancelada porque o jogo fechou diz o motivo', () => {
  const view = captureView({ phase: 'failed', reason: 'game_closed' });
  assert.equal(view.text, 'Volta não lida: o jogo foi fechado antes da leitura');
  assert.equal(reasonOf({ reason: 'game_unfocused' }).what, reasonOf({ reason: 'no_focus' }).what);
});

for (const [language, failed, unproven] of [
  ['pt-BR', 'a captura do inventário não pôde ser concluída', 'não foi possível confirmar os itens da volta'],
  ['en', 'the inventory capture could not be completed', 'the items from the return could not be confirmed'],
  ['ja', 'インベントリのキャプチャを完了できませんでした', '帰還時のアイテムを確認できませんでした'],
]) {
  test(`legacy failures and an unverified return describe only what happened (${language})`, (context) => {
    context.after(() => setLanguage('pt-BR'));
    setLanguage(language);
    assert.ok(captureView({ phase: 'failed', reason: 'no_icons' }).detail.includes(failed));
    assert.ok(captureView({ phase: 'base', reason: 'return_unproven' }).detail.includes(unproven));
  });
}

test('modelo de únicos indisponível explica a leitura pendente', () => {
  const reason = 'unique_reader_off';
  const action = 'reabra o TrueDiv e, se o problema persistir, reinstale';
  assert.equal(reasonOf({ reason }).todo, action);
  for (const return_pending of [false, true]) {
    const view = captureView({ phase: 'pending', reason, return_pending });
    assert.equal(view.text, 'Leitura pendente: o leitor de únicos está indisponível');
    assert.equal(view.action, action);
    assert.equal(view.short, 'Reabra o TrueDiv');
    assert.doesNotMatch(view.detail, /abra o inventário|loot/i);
  }
});

for (const [language, title, action, detail, remains] of [
  ['pt-BR', 'Lucro parcial', 'no Refúgio, deixe o inventário aberto, sem o mouse sobre os itens', 'O lucro é parcial porque um tooltip do jogo cobriu algumas células do inventário. Para conferir as células cobertas, no Refúgio, deixe o inventário aberto, sem o mouse sobre os itens.', 'As células cobertas na volta não puderam ser conferidas: o lucro da última entrada fica parcial.'],
  ['en', 'Partial profit', 'in the Hideout, keep your inventory open with the mouse away from items', 'Profit is partial because a game tooltip covered some inventory cells. To check the covered cells, in the Hideout, keep your inventory open with the mouse away from items.', 'The cells covered on return could not be checked, so profit from the last entry stays partial.'],
  ['ja', '部分的な利益', '隠れ家でインベントリを開いたまま、アイテムからマウスを離してください', 'ゲーム内のツールチップでインベントリの一部のセルが隠れました。利益は読み取れた分のみです。隠れたセルを確認するには、隠れ家でインベントリを開いたまま、アイテムからマウスを離してください。', '隠れたセルを確認できなかったため、直前の入場の利益は読み取れた分のみです。'],
]) {
  test(`covered cells explain the partial profit (${language})`, (context) => {
    context.after(() => setLanguage('pt-BR'));
    setLanguage(language);
    const reason = 'tooltip_partial';
    const pending = captureView({ phase: 'pending', reason, return_pending: true });
    assert.equal(pending.text, title);
    assert.equal(pending.action, action);
    assert.equal(pending.detail, detail);
    const interrupted = captureView({ phase: 'pending', reason, return_pending: false });
    assert.equal(interrupted.detail, remains);
    assert.equal(interrupted.action, undefined);
    for (const phase of ['pending', 'base']) {
      const noGain = captureView({ phase, reason: 'tooltip_covered', return_pending: false });
      assert.equal(noGain.detail, remains);
      assert.equal(noGain.action, undefined);
      assert.notEqual(noGain.short, title);
    }
    assert.equal(captureView({ phase: 'base', reason }).detail, remains);
    assert.notEqual(captureView({ phase: 'pending', reason: 'tooltip_covered', return_pending: true }).text, title);
  });
}

for (const [language, short] of [
  ['pt-BR', 'Leitura pendente · tire o mouse dos itens'],
  ['en', 'Capture pending · move the mouse away from items'],
  ['ja', '読み取り保留中・アイテムからマウスを離してください'],
]) {
  test(`pending tooltip capture asks to move the mouse (${language})`, (context) => {
    context.after(() => setLanguage('pt-BR'));
    setLanguage(language);
    const view = captureView({ phase: 'pending', reason: 'tooltip_covered', return_pending: true });
    assert.equal(view.short, short);
  });
}

test('Japanese tooltip baseline message preserves the reviewed punctuation', (context) => {
  context.after(() => setLanguage('pt-BR'));
  setLanguage('ja');
  const view = captureView({ phase: 'pending', reason: 'mouse_over_items', return_pending: false });
  assert.equal(view.detail, '基準が不完全です：ゲーム内のツールチップでインベントリの一部のセルが隠れました。基準を確認するには、アイテムからマウスを離し、インベントリを 1 秒間そのままにしてください。');
});

test('overlay: só problema, pendência, base antiga e espera de foco viram aviso', () => {
  assert.equal(captureAlert({ phase: 'failed', reason: 'grid_timeout' }), true);
  assert.equal(captureAlert({ phase: 'pending' }), true);
  assert.equal(captureAlert({ phase: 'waiting' }), true);
  assert.equal(captureAlert({ phase: 'done', gained: 2 }, { stale: true }), true);
  assert.equal(captureAlert({ phase: 'done', gained: 2 }), false);
  assert.equal(captureAlert({ phase: 'reading' }), false);
  assert.equal(captureAlert({ phase: 'base', at: '2026-11-30T10:00:00Z' }, { stale: true }), false);
  assert.equal(captureAlert(null), false);
});

test('estado do mapa indica a base de sua entrada e orienta quando falta', () => {
  const dirty = { phase: 'pending', reason: 'no_base', return_pending: false };
  assert.equal(captureAlert(dirty), true);
  assert.equal(captureView(dirty).text, 'Sem base para o próximo mapa');
  assert.match(captureView(dirty).detail, /Abra o inventário no Refúgio.*antes de entrar no mapa/);

  const fresh = { phase: 'map', base_at: '2026-11-30T10:00:00Z' };
  assert.match(captureView(fresh, { stale: true }).text, /^Base lida/);
  const missing = { phase: 'map', reason: 'no_base' };
  assert.equal(captureAlert(missing), true);
  assert.equal(captureView(missing).text, 'Sem base neste mapa');
  assert.match(captureView(missing).short, /abra o inventário no Refúgio/);
  assert.match(captureView(missing).detail, /próximo mapa/);
  const next = captureView({ phase: 'base', at: fresh.base_at, reason: 'no_base' });
  assert.match(next.text, /Base lida.*próximo mapa/);
  assert.match(next.detail, /loot da entrada anterior ficou de fora/);
  assert.equal(captureView({ phase: 'reading' }, { stale: true }).text, 'Lendo a volta…');
});

test('new item art explains the fresh Hideout reading in every language', () => {
  const status = { phase: 'pending', reason: 'item_art_reload', base_lost: true, return_pending: false };
  try {
    for (const [lang, downloaded, hideout] of [
      ['en', /New item art was downloaded/, /Hideout/],
      ['pt-BR', /Novos ícones de itens foram baixados/, /Refúgio/],
      ['ja', /新しいアイテムアイコンをダウンロード/, /隠れ家/],
    ]) {
      setLanguage(lang);
      const view = captureView(status);
      assert.match(view.text, downloaded);
      assert.match(view.action, hideout);
      assert.equal(view.tone, 'warn');
    }
  } finally {
    setLanguage('pt-BR');
  }
});

test('base perdida no Refúgio fica em alerta até uma nova leitura', () => {
  const missing = { phase: 'pending', reason: 'no_base', return_pending: false };
  const lost = { ...missing, base_lost: true };
  assert.equal(captureView(missing).tone, 'warn');
  assert.equal(captureAlert(lost), true);
  const view = captureView(lost);
  assert.equal(view.tone, 'bad');
  assert.equal(view.text, 'Base perdida');
  assert.match(view.short, /^Base perdida · reabra o inventário$/);
  assert.match(view.action, /antes do mapa$/);
  assert.deepEqual(reactionCandidates({ alive: true, location: 'hideout', capture: lost }), []);
  assert.equal(captureAlert({ phase: 'base' }), false);
});

test('página: o botão que some debaixo do mouse parado solta o clique; o que aparece espera o mouse mexer', () => {
  const sent = [];
  let control = null;
  globalThis.document = { elementFromPoint: () => ({ closest: () => control }) };
  const state = { passthrough: true, settingsOpen: false, minimal: false, inMap: false, barBottom: 28.9, windowBottom: 190 };
  const page = useOverlayPointer({ setPointer: () => sent.push('config'), setInteractive: (v) => sent.push(v) }, () => state);
  const button = { closest: () => null };
  page.send();
  page.onMouseMove({ clientX: 50, clientY: 90 });
  control = button;
  page.send();
  assert.deepEqual(sent, ['config'], 'a página não vê o mouse na barra de arrastar: o ponto velho não segura o clique');
  page.onMouseMove({ clientX: 50, clientY: 100 });
  page.send();
  assert.deepEqual(sent, ['config', true]);
  control = null;
  page.send();
  page.send();
  assert.deepEqual(sent, ['config', true, false], 'a dica fechou, configuração igual');
  control = button;
  page.onMouseMove({ clientX: 51, clientY: 100 });
  page.leave();
  assert.equal(page.hovered.value, false);
  control = null;
  page.send();
  control = button;
  page.onMouseMove({ clientX: 50, clientY: 100 });
  assert.deepEqual(sent, ['config', true, false, true, true], 'depois de sair, a volta ao botão é mandada de novo');
});

// The long risk notice remains in Settings and Review; this wording fits the overlay's 2 lines.
test('aviso sem tecla confirmada: a frase curta do overlay', () => {
  const what = 'a tecla do inventário não foi confirmada';
  const todo = 'abra o inventário no Refúgio ou confirme a tecla nas Configurações';
  assert.deepEqual(reasonOf({ reason: 'no_key' }), { what, todo });
  const prefixes = { failed: 'Volta não lida', pending: 'Leitura pendente' };
  for (const [phase, prefix] of Object.entries(prefixes)) {
    const view = captureView({ phase, reason: 'no_key', return_pending: true });
    assert.deepEqual([view.text, view.action], [`${prefix}: ${what}`, todo]);
  }
});
