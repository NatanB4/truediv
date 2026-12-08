import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { LEGACY_LANGUAGE, languageRegistry } from '../overlay/src/i18n/languages.js';
import en from '../overlay/src/i18n/en.js';
import { useUnreadableRuns } from '../overlay/src/dashboard/unreadableRuns.js';
import { engineMessageText, sessionPromptView } from '../overlay/src/engineTexts.js';
import { setLanguage } from '../overlay/src/i18n/index.js';
import { open } from './mascot_lifecycle_kit.mjs';

test('Confirm key on first launch opens the inventory key setting', async (t) => {
  const view = await open(t, null);
  await view.setLanguage('pt-BR');
  await view.state(null, { health: { inventory_key: { confirmed: false } } });
  const confirm = view.button('Confirmar a tecla')[0];
  assert.ok(confirm);
  await view.click(confirm);
  assert.ok(view.find(({ props }) => props['data-setting-id'] === 'capture-key'));
});
import { component, mount, settle, text, vue } from './click_dom.mjs';

const fixture = (path) => JSON.parse(readFileSync(new URL(path, import.meta.url), 'utf8'));
const codes = fixture('../overlay/src/i18n/engine-codes.json');
const legacy = fixture('../tests/fixtures/engine_messages_legacy.json');

test('loot exclusion and restoration notices localize both the stable item ID and the legacy name', () => {
  setLanguage('en');
  try {
    for (const code of ['engine.loot.excluded', 'engine.loot.restored']) {
      assert.match(engineMessageText({ code, item_id: 'unique_unidentified', params: { name: 'unique_unidentified' } }), /Unconfirmed unique/);
      assert.match(engineMessageText({ code, params: { name: 'Único a confirmar' } }), /Unconfirmed unique/);
      assert.match(engineMessageText({ code, item_id: 'unique:Headhunter', params: { name: 'Headhunter' } }), /Headhunter/);
    }
  } finally {
    setLanguage('pt-BR');
  }
});

test('the overlay registers each exported engine code with the same fields and the exact Portuguese template', () => {
  const expected = Object.keys(codes).sort();
  assert.equal(expected.length, 250);
  for (const { code: locale, complete, catalog } of languageRegistry) {
    const actual = Object.keys(catalog)
      .filter((key) => key.startsWith('engine.'))
      .sort();
    assert.deepEqual(
      actual.filter((key) => !Object.hasOwn(codes, key)),
      [],
      locale,
    );
    if (complete) assert.deepEqual(actual, expected, locale);
    for (const code of actual) {
      const message = catalog[code];
      if (!complete && typeof message === 'string' && !message.trim()) continue;
      assert.ok(typeof message === 'string' && message.trim(), code);
      const placeholders = new Set([...message.matchAll(/\{(\w+)\}/g)].map(([, name]) => name));
      assert.deepEqual([...placeholders].sort(), [...codes[code].params].sort(), code);
      if (locale === LEGACY_LANGUAGE) assert.equal(message, codes[code][LEGACY_LANGUAGE], code);
    }
  }
});

function event(type, suffix, params) {
  const code = 'engine.' + suffix;
  return { type, code, params: params ?? legacy[code].params, message: legacy[code].message };
}

test('feed lists keep their exact punctuation for current languages and legacy feed names', (context) => {
  context.after(() => setLanguage('pt-BR'));
  for (const [locale, expected] of [
    ['pt-BR', 'Preços atualizados. Falhou: poe.ninja, comunitário.'],
    ['en', 'Prices updated. Failed: poe.ninja, community.'],
    ['ja', '価格を更新しました。失敗した取得元：poe.ninja、コミュニティ。'],
  ]) {
    setLanguage(locale);
    for (const feeds of ['ninja,community', 'poe.ninja, comunitário']) {
      assert.equal(engineMessageText(event('price_refresh', 'price.updated_partial', { feeds })), expected);
    }
  }
});

for (const [language, field, quantity, uses, limit] of [
  ['pt-BR', 'Preço', 'Quantidade', 'Usos', '1.234'],
  ['en', 'Price', 'Quantity', 'Uses', '1,234'],
  ['ja', '価格', '数量', '使用回数', '1,234'],
]) {
  test(`engine parameters are displayed in ${language}`, (context) => {
    context.after(() => setLanguage('pt-BR'));
    setLanguage(language);
    const price = engineMessageText(
      event('error', 'cost.number_limit', {
        field: 'price',
        limit: 1234,
        unit: 'div',
      }),
    );
    assert.ok(price.startsWith(field), price);
    assert.ok(price.includes(`${limit} div`), price);
    assert.ok(engineMessageText(event('error', 'cost.number_required', { field: 'quantity' })).startsWith(quantity));
    assert.ok(engineMessageText(event('error', 'cost.number_negative', { field: 'uses' })).startsWith(uses));
    const community = engineMessageText(event('error', 'community.price_invalid', { limit: 1234 }));
    assert.ok(community.includes(limit), community);
  });

  test(`backup timestamps are shown in ${language}`, (context) => {
    context.after(() => setLanguage('pt-BR'));
    setLanguage(language);
    const at = '2026-12-05T22:30:00-03:00';
    const expected = new Intl.DateTimeFormat(language, {
      day: '2-digit',
      month: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    })
      .format(new Date(at))
      .replace(',', '');
    for (const code of ['backup.restored', 'backup.demo_restored', 'recovery.corrupt_with_copy', 'recovery.newer_with_copy']) {
      const rendered = engineMessageText(event('notice', code, { ...legacy['engine.' + code].params, at }));
      assert.ok(rendered.includes(expected), rendered);
    }
  });
}

test('Japanese session prompt joins sentences without a space after the full stop', (context) => {
  context.after(() => setLanguage('pt-BR'));
  setLanguage('ja');
  const detail = 'データベースを待機中です。';
  assert.match(sessionPromptView({ reason: 'busy', detail }).text, /^データベースを待機中です。エンジン/);
  assert.match(sessionPromptView({ dbProblem: true, detail }).text, /^データベースを待機中です。この確認画面/);
});

test('five real engine messages render in the dashboard and stay translated when the language changes live', async (context) => {
  const screen = await open(context);
  const footer = () => text(screen.find((element) => element.tag === 'footer'));
  const cases = [
    [event('notice', 'backup.copied', { filename: 'maps.db' }), ['Cópia feita: maps.db.', 'Backup created: maps.db.', 'バックアップを作成しました：maps.db。']],
    [
      event('notice', 'loot.excluded', { name: 'Chaos Orb' }),
      ['Chaos Orb saiu do loot deste mapa.', "Chaos Orb was excluded from this map's loot.", 'Chaos Orb をこのマップの戦利品から除外しました。'],
    ],
    [
      event('notice', 'quality.cell_added', { name: 'Exalted Orb', quantity: 1234 }),
      [
        'Exalted Orb ×1.234 entrou no loot deste mapa.',
        "Exalted Orb ×1,234 was added to this map's loot.",
        'Exalted Orb ×1,234 をこのマップの戦利品に追加しました。',
      ],
    ],
    [
      event('error', 'command.db_busy'),
      [
        'O banco está travado por outro programa. Tente este pedido de novo quando o banco for liberado.',
        'Another program has locked the database. Retry this request when the database is available.',
        '別のプログラムがデータベースをロックしています。ロックが解除されたら、この操作を再試行してください。',
      ],
    ],
    [event('notice', 'stats.hideout_paused'), ['Tempo no Refúgio pausado.', 'Time in the Hideout is paused.', '隠れ家での時間計測を一時停止しました。']],
  ];
  for (const [message, expected] of cases) {
    await screen.setLanguage('pt-BR');
    await screen.receive(message);
    assert.ok(footer().includes(expected[0]), footer());
    for (const [index, language] of ['pt-BR', 'en', 'ja'].entries()) {
      await screen.setLanguage(language);
      assert.ok(footer().includes(expected[index]), footer());
    }
  }
  await screen.receive({ type: 'notice', code: 'engine.future.notice', message: 'Mensagem de reserva.' });
  assert.ok(footer().includes('Mensagem de reserva.'));
  await screen.receive({ type: 'notice', message: 'Mensagem do motor antigo.' });
  assert.ok(footer().includes('Mensagem do motor antigo.'));
});

test('status text and visible logs keep their codes in the dashboard footer', async (context) => {
  const screen = await open(context);
  const footer = () => text(screen.find((element) => element.tag === 'footer'));
  await screen.setLanguage('en');
  await screen.state(null, event('state', 'capture.waiting_return'));
  assert.ok(footer().includes('Waiting for a return from a map.'), footer());
  await screen.receive(event('log', 'capture.captured_open', { elapsed: 78 }));
  assert.ok(footer().includes('The inventory was already open. (78 ms)'), footer());
  await screen.setLanguage('ja');
  assert.ok(footer().includes('インベントリはすでに開いていました（78 ms）。'), footer());
  await screen.receive({ ...event('db_wait', 'startup.wait_full'), kind: 'full' });
  const page = () => text(screen.find((element) => element.tag === 'root'));
  assert.ok(page().includes('空き容量を確保すると自動で開きます。'));
  await screen.setLanguage('en');
  assert.ok(page().includes('Free up disk space and it will open automatically.'));
});

test('an expected unreadable-run error is identified by its code and unknown errors stay generic', (context) => {
  context.after(() => setLanguage('pt-BR'));
  setLanguage('en');
  const panel = useUnreadableRuns({ command() {} });
  panel.open();
  const failure = { type: 'error', cmd: 'unreadable_runs', params: {} };
  assert.equal(panel.onMessage({ ...failure, code: 'engine.command.period_invalid', message: 'different wording' }), true);
  assert.equal(panel.feedback.value, 'Invalid period.');
  setLanguage('ja');
  assert.equal(panel.feedback.value, '期間が無効です。');
  panel.refresh();
  assert.equal(panel.onMessage({ ...failure, code: 'engine.future.invalid', message: 'Período inválido.' }), true);
  setLanguage('en');
  assert.equal(panel.feedback.value, en['dashboard.maps.unreadable.couldLoadUnreadableMapsTryRefreshing']);
});

test('a coded backup reason and a cooldown use the current language while preserving the legacy reason', async (context) => {
  context.after(() => setLanguage('pt-BR'));
  const [BackupsSection, PriceStatus] = await Promise.all([component('dashboard/BackupsSection.vue'), component('dashboard/PriceStatus.vue')]);
  const backup = { name: 'old.db', at: '2026-12-02T09:00:00Z', kind: 'manual', size: 4096, restorable: false };
  const result = { ...event('price_refresh', 'price.cooldown', { wait: 1234 }), status: 'cooldown' };
  const screen = mount(() => [
    vue.h(BackupsSection, {
      backups: {
        items: [
          { ...backup, reason: 'Mensagem de reserva.', reason_message: event(undefined, 'backup.damaged') },
          { ...backup, name: 'older.db', reason: 'Motivo do motor antigo.' },
        ],
      },
    }),
    vue.h(PriceStatus, { result }),
  ]);
  context.after(screen.unmount);
  for (const [language, duration, reason] of [
    ['pt-BR', '1.234 s', 'Cópia danificada: não dá para restaurar.'],
    ['en', '1,234 s', 'The backup is damaged and cannot be restored.'],
    ['ja', '1,234秒', 'バックアップが破損しているため、復元できません。'],
  ]) {
    setLanguage(language);
    await settle();
    const contents = text(screen.find((element) => element.tag === 'root'));
    assert.ok(contents.includes(duration), contents);
    assert.ok(contents.includes(reason), contents);
    assert.ok(contents.includes('Motivo do motor antigo.'));
  }
});
