// Texto da espera pelo foco do jogo na volta (overlay/src/capture.js). Rodar: node --test tools/capture_view_test.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { captureAlert, captureView, reasonOf } from '../overlay/src/capture.js';
import { setLanguage } from '../overlay/src/i18n/index.js';
import { reactionCandidates } from '../overlay/src/mascot-reactions.js';
import { useOverlayPointer } from '../overlay/src/useOverlayPointer.js';
import './overlay_pointer_cases.mjs'; // mouse do overlay (roda junto: a lista de testes do package.json não muda)
import './overlay_pointer_late.mjs';

test('volta esperando o foco do jogo: em andamento, com o que fazer', () => {
  const view = captureView({ phase: 'waiting', reason: 'game_unfocused', return_pending: true });
  assert.equal(view.text, 'A volta espera o jogo');
  assert.equal(view.short, 'Esperando o jogo');
  assert.equal(view.tone, 'busy');
  assert.equal(view.action, 'volte ao PoE 2 para ler');
  assert.match(view.detail, /Nenhuma tecla/);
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
  assert.match(captureView(dirty).detail, /Abra o inventário no Hideout.*antes de entrar no mapa/);

  const fresh = { phase: 'map', base_at: '2026-11-30T10:00:00Z' };
  assert.match(captureView(fresh, { stale: true }).text, /^Base lida/);
  const missing = { phase: 'map', reason: 'no_base' };
  assert.equal(captureAlert(missing), true);
  assert.equal(captureView(missing).text, 'Sem base neste mapa');
  assert.match(captureView(missing).short, /abra o inventário no Hideout/);
  assert.match(captureView(missing).detail, /próximo mapa/);
  const next = captureView({ phase: 'base', at: fresh.base_at, reason: 'no_base' });
  assert.match(next.text, /Base lida.*próximo mapa/);
  assert.match(next.detail, /loot da entrada anterior ficou de fora/);
  assert.equal(captureView({ phase: 'reading' }, { stale: true }).text, 'Lendo a volta…');
});

test('base perdida no Hideout fica em alerta até uma nova leitura', () => {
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

// O aviso de risco, longo, fica nas Configurações e na Verificação; aqui a frase cabe nas 2 linhas do overlay.
test('aviso sem tecla confirmada: a frase curta do overlay', () => {
  const what = 'a tecla do inventário não foi confirmada';
  const todo = 'abra o inventário no Hideout ou confirme a tecla nas Configurações';
  assert.deepEqual(reasonOf({ reason: 'no_key' }), { what, todo });
  const prefixes = { failed: 'Volta não lida', pending: 'Leitura pendente' };
  for (const [phase, prefix] of Object.entries(prefixes)) {
    const view = captureView({ phase, reason: 'no_key', return_pending: true });
    assert.deepEqual([view.text, view.action], [`${prefix}: ${what}`, todo]);
  }
});
