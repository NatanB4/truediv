import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { test } from 'node:test';
import { component, mount, settle, text, vue } from './click_dom.mjs';
import { bootMain } from './electron_main_kit.mjs';
import { displayNumber, setLanguage, t } from '../overlay/src/i18n/index.js';
import ptBR from '../overlay/src/i18n/pt-BR.js';
import en from '../overlay/src/i18n/en.js';
import ja from '../overlay/src/i18n/ja.js';
import { startupChecks } from '../overlay/src/engineHealth.js';
import { outsideTexts } from '../overlay/src/dashboard/mapDropsOutside.js';
import { useEngineReplies } from '../overlay/src/dashboard/useEngineReplies.js';
import { useUnreadableRuns } from '../overlay/src/dashboard/unreadableRuns.js';

const setWindow = () => {
  globalThis.window = { truediv: { command() {} }, addEventListener() {}, removeEventListener() {}, innerWidth: 1280, innerHeight: 800 };
};

for (const [language, baseTitle, returnTitle, baseHint, pendingHint, nextHint, action, oldCopy] of [
  [
    'pt-BR',
    'Leitura da entrada a conferir · ',
    'Volta desta entrada sem leitura válida · ',
    'Escolha a base desta entrada.',
    'Some na próxima leitura completa · abra o inventário no Refúgio',
    'Na próxima, abra o inventário no Refúgio',
    'Escolher a base',
    /Loot do mapa de fora|loot desse mapa ficou fora da conta/i,
  ],
  [
    'en',
    'Entry capture needs review · ',
    'No valid return capture for this entry · ',
    'Choose the baseline for this entry.',
    'Clears on the next complete capture · open your inventory in the Hideout',
    'Next time, open your inventory in the Hideout',
    'Choose the baseline',
    /loot (?:was )?excluded|left out of the total/i,
  ],
  [
    'ja',
    'この入場の読み取りを確認してください · ',
    'この入場の帰還時に有効な読み取りがありません · ',
    'この入場の基準を選んでください。',
    '次の完全な読み取りで消えます · 隠れ家でインベントリを開いてください',
    '次回は隠れ家でインベントリを開いてください',
    '基準を選ぶ',
    /戦利品は対象外|戦利品は除外/,
  ],
]) {
  test(`entry notices give reading and baseline hints in ${language}`, async (context) => {
    setWindow();
    const previousStorage = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: () => null, setItem() {} } });
    context.after(() => {
      if (previousStorage) Object.defineProperty(globalThis, 'localStorage', previousStorage);
      else delete globalThis.localStorage;
    });
    context.after(() => setLanguage('pt-BR'));
    setLanguage(language);
    const Button = await component('dashboard/NoticesButton.vue');
    const at = '2026-12-07T14:00:00+00:00';
    const payload = vue.ref({ open: 0, items: [] });
    const screen = mount(() => vue.h(Button, { notices: payload.value, sessionId: 1 }));
    context.after(() => screen.unmount());
    await screen.click(screen.find(({ props }) => props['aria-expanded'] === false));
    const panel = () => text(screen.find(({ props }) => props.role === 'dialog'));
    for (const [index, [scenario, phase, noticeAction, expectedHint]] of [
      ['failed return waiting', 'failed', 'wait', nextHint],
      ['failed return still pending', 'failed', 'after_map', nextHint],
      ['failed return after the next map', 'failed', null, nextHint],
      ['failed second entry with a saved first return', 'failed', 'base', nextHint],
      ['single entry with no base', 'base', 'base', baseHint],
      ['one of two entries lost its base', 'base', 'base', baseHint],
    ].entries()) {
      const failed = phase === 'failed';
      const run = { name: 'Pit', seed: index + 7, started_at: at };
      const reason = failed ? 'read_error' : 'no_base';
      payload.value = { open: 1, items: [{ id: index + 1, at, phase, reason, action: noticeAction, run }] };
      await settle();
      const expectedTitle = failed
        ? returnTitle + t('overlay.capture.gridCouldnTBeRead')
        : baseTitle + t('overlay.capture.validInventoryCaptureMadeBeforeMap');
      assert.ok(panel().includes(expectedTitle), scenario);
      assert.ok(panel().includes(expectedHint), `${scenario}: ${panel()}`);
      if (failed) assert.ok(!panel().includes(pendingHint), scenario);
      assert.equal(panel().includes(baseHint), !failed, scenario);
      assert.equal(screen.button(action).length, noticeAction === 'base' ? 1 : 0, scenario);
      assert.doesNotMatch(panel(), oldCopy);
    }
    const run = { name: 'Pit', seed: 7, started_at: at };
    payload.value = { open: 1, items: [{ id: 10, at, phase: 'failed', reason: 'relog_abandoned', run }] };
    await settle();
    assert.ok(panel().includes(t('overlay.capture.relogAbandoned')));
    assert.ok(panel().includes(t('overlay.capture.relogAbandonedHint')));
    assert.ok(!panel().includes(nextHint));

    payload.value = { open: 1, items: [{ id: 11, at, phase: 'pending', reason: 'return_unproven', run }] };
    await settle();
    assert.ok(panel().includes(t('overlay.capture.returnUnprovenTitle')));
    assert.ok(panel().includes(t('overlay.capture.returnUnprovenDetail')));
  });
}

test('editing or leaving a selected item uses the same localized name as choosing it', async () => {
  const Picker = await component('dashboard/ItemPicker.vue');
  setLanguage('en');
  const catalog = [{ id: 'unique_unidentified', name: 'Único a confirmar', category: 'Uniques' }];
  const updates = [];
  const screen = mount(() => vue.h(Picker, { catalog, modelValue: catalog[0].id, 'onUpdate:modelValue': (id) => updates.push(id) }));
  try {
    const input = screen.find(({ tag }) => tag === 'input');
    input.props.onFocus();
    await settle();
    screen.find((el) => el.props.role === 'option').props.onMousedown({ preventDefault() {} });
    await settle();
    assert.equal(input.value, 'Unconfirmed unique');
    assert.deepEqual(updates, ['unique_unidentified']);
    input.props.onInput();
    assert.deepEqual(updates, ['unique_unidentified'], 'the unchanged translated label keeps the selection');
    input.props.onBlur();
    await settle();
    assert.equal(input.value, 'Unconfirmed unique');
  } finally {
    screen.unmount();
    setLanguage('pt-BR');
  }
});

test('item search with no match uses the default text and retains a caller override', async () => {
  const Picker = await component('dashboard/ItemPicker.vue');
  const emptyText = vue.ref(undefined);
  const screen = mount(() => vue.h(Picker, { catalog: [{ id: 'chaos', name: 'Chaos Orb' }], emptyText: emptyText.value }));
  try {
    const input = screen.find(({ tag }) => tag === 'input');
    input.value = 'no such item';
    input.props['onUpdate:modelValue'](input.value);
    input.props.onInput();
    await settle();
    for (const [locale, expected] of [
      ['pt-BR', 'Nenhum item com esse nome no catálogo.'],
      ['en', 'No item with that name in the catalog.'],
      ['ja', 'その名前のアイテムはカタログにありません。'],
    ]) {
      setLanguage(locale);
      await settle();
      assert.ok(
        screen.find((el) => text(el) === expected),
        expected,
      );
    }
    emptyText.value = 'Override';
    await settle();
    assert.ok(screen.find((el) => text(el) === 'Override'));
  } finally {
    screen.unmount();
    setLanguage('pt-BR');
  }
});

test('known Portuguese unreadable-run errors are translated in English and Japanese, even after the error arrives', () => {
  const key = 'engine.command.period_invalid';
  for (const [locale, expected] of [
    ['en', en[key]],
    ['ja', ja[key]],
  ]) {
    setLanguage(locale);
    const panel = useUnreadableRuns({ command() {} });
    panel.open();
    assert.equal(panel.onMessage({ type: 'error', cmd: 'unreadable_runs', message: 'Período inválido.' }), true);
    assert.equal(panel.feedback.value, expected);
    setLanguage('pt-BR');
    assert.equal(panel.feedback.value, 'Período inválido.');
  }
});

test('a saved choice applies before the first BrowserWindow and survives a live change', async () => {
  const folder = mkdtempSync(join(tmpdir(), 'truediv-language-'));
  const file = join(folder, 'window.json');
  writeFileSync(file, JSON.stringify({ language: 'ja', dashboardZoom: 1.2 }));
  const app = await bootMain({ folder, systemLanguages: ['en-US'] });
  assert.equal(app.windows[1].options.title, ja['electron.dashboardWindow.title']);
  app.openDashboard().ask('set-language', 'en');
  assert.deepEqual(JSON.parse(readFileSync(file, 'utf8')).language, 'en');
  assert.equal(JSON.parse(readFileSync(file, 'utf8')).dashboardZoom, 1.2);
  app.openDashboard().ask('set-language', { language: 'ja' });
  assert.equal(JSON.parse(readFileSync(file, 'utf8')).language, 'en');
});

test('a new Electron launch uses the preferred system language rather than the app locale', async () => {
  const app = await bootMain({ systemLanguages: ['ja-JP', 'en-US'], appLocale: 'en-US' });
  assert.equal(app.windows[1].options.title, ja['electron.dashboardWindow.title']);
});

test('display numbers are formatted explicitly, while a PID stays an identifier', () => {
  setLanguage('pt-BR');
  const game = startupChecks({ health: { game: { running: true, pid: 12345 } } }).find(({ id }) => id === 'game');
  assert.match(game.detail, /PID 12345\b/);
  assert.doesNotMatch(game.detail, /12[.,]345/);
  assert.equal(t('prices.votes', { count: 12345 }), '12.345 votos');
  assert.equal(t('dashboard.stock.moreItems', { first: 'Chaos Orb', remaining: displayNumber(12345) }), 'Chaos Orb e mais 12.345');
});

test('missing localized copy falls back to PT-BR, and unknown keys are never printed', () => {
  const key = 'settings.language.label';
  const original = en[key];
  const mapKey = 'common.count.maps';
  const originalMap = ja[mapKey];
  setLanguage('en');
  try {
    delete en[key];
    assert.equal(t(key), ptBR[key]);
    assert.equal(t('engine.missing'), '—');
    delete ja[mapKey];
    setLanguage('ja');
    assert.equal(t(mapKey, { count: 1 }), '1 mapa');
  } finally {
    en[key] = original;
    ja[mapKey] = originalMap;
    setLanguage('pt-BR');
  }
});

test('the Japanese map exclusion ends with Japanese punctuation in both states', () => {
  setLanguage('ja');
  const outside = { counted: 0, partial: 0, open: 0, unfinished: 0, unreadable: 3, other_league: 0, no_league: 0 };
  try {
    assert.match(outsideTexts({ maps: [], outside, range: 'all', session: 'all' }).empty.title, /。$/u);
    assert.match(outsideTexts({ maps: [{}], outside, range: 'all', session: 'all' }).note, /。$/u);
  } finally {
    setLanguage('pt-BR');
  }
});

test('save timeouts retranslate in a mounted dashboard without changing Python replies', async (context) => {
  setWindow();
  context.mock.timers.enable({ apis: ['setTimeout'] });
  let replies;
  const screen = mount(() =>
    vue.h({
      setup() {
        replies = useEngineReplies({ command() {}, saveSupportBundle: async () => ({ ok: true }) });
        return () => vue.h('div', [replies.dataInfo.bundle?.message, replies.exported.value?.message].filter(Boolean).join(' / '));
      },
    }),
  );
  try {
    await replies.dataInfo.saveBundle();
    replies.exportCsv(4);
    setLanguage('ja');
    context.mock.timers.tick(120_000);
    await settle();
    const keys = ['dashboard.useEngineReplies.truedivDidReceiveConfirmationReportTime', 'dashboard.useEngineReplies.engineTookTooLongPrepareCsv'];
    for (const [locale, expected] of [
      ['ja', ja],
      ['en', en],
    ]) {
      setLanguage(locale);
      await settle();
      assert.ok(screen.find((el) => text(el) === keys.map((key) => expected[key]).join(' / ')));
    }
    replies.onMessage({ type: 'support_bundle', ok: false, message: 'Mensagem original do motor.' });
    await settle();
    assert.ok(screen.find((el) => text(el).startsWith('Mensagem original do motor.')));
  } finally {
    screen.unmount();
    setLanguage('pt-BR');
  }
});

test('PT-BR terminology and examples follow the review decisions', () => {
  assert.equal(ptBR['dashboard.maps.cells.waystoneTier'], 'Nível da Pedra-guia');
  assert.equal(ptBR['dashboard.maps.cells.chooseTier'], 'Escolher nível');
  assert.match(ptBR['electron.dashboardWindow.zoomCtrlResets'], /Ctrl\+0/);
  assert.equal(ptBR['settings.overlayPreview.sessionDivH'], 'Sessão: 19,2 div/h');
  assert.equal(ptBR['dashboard.itemDetail.eG'], 'ex.: 0,15');
  assert.equal(ptBR['common.dismissedNotice'], 'aviso dispensado');
  setLanguage('pt-BR');
  assert.equal(t('dashboard.costProfiles.componentS', { length: 1, count: 1 }), '1 componente');
  assert.equal(t('dashboard.costProfiles.componentS', { length: 2, count: 2 }), '2 componentes');
  assert.doesNotMatch(
    Object.entries(ptBR)
      .filter(([key, message]) => !key.startsWith('engine.') && typeof message === 'string')
      .map(([, message]) => message)
      .join('\n'),
    /\ba Div\/h|\bwaystones?\b|\btablets?\b|\bcomponente\(s\)/u,
  );
});

test('open help popovers and retention choices retranslate without remounting', async () => {
  setWindow();
  const [LevelStats, NoiseVerdict, Data] = await Promise.all([
    component('dashboard/LevelStats.vue'),
    component('dashboard/NoiseVerdict.vue'),
    component('dashboard/DataSection.vue'),
  ]);
  const screen = mount(() =>
    vue.h('div', [
      vue.h(LevelStats),
      vue.h(NoiseVerdict, { strategies: [{ runs: 8, profile_id: 'a', p50: 2, p50_low: 1, p50_high: 3, div_per_hour_real: 8, real_seconds: 600 }] }),
      vue.h(Data, { info: { usage: { choices: [0, 7, 14, 30], retention_days: 14 } } }),
    ]),
  );
  try {
    for (const key of ['dashboard.levelStats.whatLevelMeans', 'dashboard.noiseVerdict.whatIntervalMeans']) {
      const trigger = screen.find((el) => el.props['aria-label'] === t(key));
      assert.ok(trigger, key);
      await trigger.props.onClick({ stopPropagation() {} });
    }
    const keys = [
      'dashboard.levelStats.mapAreaLevelReadGameLog',
      'dashboard.noiseVerdict.rangeWhereTrueMedianProfitExpected',
      'dashboard.dataSection.keepEverything',
      'dashboard.dataSection.days2',
    ];
    for (const [locale, expected] of [
      ['en', en],
      ['ja', ja],
    ]) {
      setLanguage(locale);
      await settle();
      for (const key of keys)
        assert.ok(
          screen.find((el) => el.tag === '#t' && text(el).includes(expected[key])),
          key,
        );
    }
  } finally {
    screen.unmount();
    setLanguage('pt-BR');
  }
});

test('Japanese confirmation prompts use complete sentences with the selected session and league', async () => {
  const { renderer } = await import('./render_kit.mjs');
  const draw = await renderer({ SessionPrompt: 'dashboard/SessionPrompt.vue', LeagueDialog: 'dashboard/LeagueDialog.vue' });
  const prompt = await draw('SessionPrompt', { prompt: { name: '<Farm>', maps: 3, profit_divine: 1.25, unreadable: 1 }, engine: { ready: true } }, 'ja');
  assert.match(prompt.text, /Farm.*を続け.*新しいセッション/u);
  assert.doesNotMatch(prompt.html, /<Farm>/);
  assert.match(prompt.html, /<strong[^>]*>&lt;Farm&gt;<\/strong>/);
  assert.match(prompt.html, /<span[^>]*class="[^"]*text-amber-300[^"]*"[^>]*aria-hidden="true">\?<\/span>/);
  setLanguage('ja');
  try {
    assert.ok(prompt.text.includes(t('common.confidence.excludedTotal', { value1: t('common.unreadableMap') })));
  } finally {
    setLanguage('pt-BR');
  }
  const league = await draw(
    'LeagueDialog',
    { league: { id: 'A', name: 'A', confirmed: false, unconfirmed_maps: 3, available: [{ id: 'A', name: 'A' }] } },
    'ja',
  );
  assert.match(league.text, /確認前.*3.*マップ.*適用/u);
  assert.doesNotMatch(league.text, /feitos/u);
});

test('the league switch sentence bolds the chosen name as text', async (context) => {
  setWindow();
  const originalDocument = globalThis.document;
  globalThis.document = { activeElement: null };
  context.after(() => (globalThis.document = originalDocument));
  const LeagueDialog = await component('dashboard/LeagueDialog.vue');
  const league = { id: 'A', name: 'A', confirmed: true, available: [{ id: 'A', name: 'A' }, { id: 'B', name: '<Breu>' }] };
  const screen = mount(() => vue.h(LeagueDialog, { league }));
  try {
    const radio = screen.find((el) => el.tag === 'input' && el.props.value === 'B');
    radio.props['onUpdate:modelValue']('B');
    for (const locale of ['pt-BR', 'en', 'ja']) {
      setLanguage(locale);
      await settle();
      const warning = screen.find((el) => el.props.role === 'status' && text(el).includes('<Breu>'));
      assert.ok(warning);
      assert.ok(screen.find((el) => el.tag === 'strong' && text(el) === '<Breu>'));
      assert.ok(text(warning).startsWith(t('dashboard.leagueDialog.switchConsequences', { league: '<Breu>' })));
    }
  } finally {
    screen.unmount();
    setLanguage('pt-BR');
  }
});

test('price status uses timestamp validity even when translated price labels differ', async () => {
  const PriceNotice = await component('components/PriceUpdateNotice.vue');
  const screen = mount(() => vue.h(PriceNotice, { live: { prices: { ninja_at: 'invalid-date', updates: { ninja: 'failed' } } } }));
  const original = en['common.price'];
  try {
    en['common.price'] = 'Unavailable price data';
    setLanguage('en');
    await settle();
    assert.ok(screen.find((el) => text(el).includes(en['overlay.prices.savedPricesDate'])));
    assert.equal(
      screen.find((el) => text(el).includes('Unavailable price data')),
      undefined,
    );
  } finally {
    en['common.price'] = original;
    screen.unmount();
    setLanguage('pt-BR');
  }
});
