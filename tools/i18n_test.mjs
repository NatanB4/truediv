import assert from 'node:assert/strict';
import { test } from 'node:test';
import { renderer } from './render_kit.mjs';

const load = () => import('../overlay/src/i18n/index.js');

test('loot category widths are valid CSS while their labels use decimal commas in pt-BR', async () => {
  const draw = await renderer({ Loot: 'dashboard/LootPanel.vue' });
  const { html, text } = await draw('Loot', {
    items: [
      {
        id: 'divine',
        name: 'Divine Orb',
        category: 'Currency',
        quantity: 1,
        total: 78.4,
      },
      {
        id: 'fragment',
        name: 'Breach Splinter',
        category: 'Fragments',
        quantity: 1,
        total: 21.6,
      },
    ],
  });
  const widths = [...html.matchAll(/style="width:([^;]+);/g)].map(([, width]) => width);
  assert.equal(widths.length, 2);
  for (const width of widths) assert.match(width, /^\d+(?:\.\d+)?%$/);
  assert.match(text, /78,4%/);
  assert.match(text, /21,6%/);
});

test('price checks translate known category IDs and fall back to the engine label for new IDs', async () => {
  const { setLanguage } = await load();
  const { startupChecks } = await import('../overlay/src/engineHealth.js');
  for (const [language, runes] of [
    ['en', 'Runes'],
    ['ja', 'ルーン'],
    ['pt-BR', 'Runas'],
  ]) {
    setLanguage(language);
    const categories = [
      { category: 'Runes', label: 'Runas' },
      { category: 'new-category', label: 'New category' },
    ];
    const checks = startupChecks({ health: {}, prices: { categories } }, null);
    assert.ok(checks.find((row) => row.id === 'price:Runes').label.startsWith(runes), language);
    assert.ok(checks.find((row) => row.id === 'price:new-category').label.startsWith('New category'));
  }
});

test('game categories from the feed use the localized label by category ID', async (context) => {
  const { setLanguage } = await load();
  const { startupChecks } = await import('../overlay/src/engineHealth.js');
  context.after(() => setLanguage('pt-BR'));
  for (const [language, labels] of [
    ['pt-BR', { UniqueCharms: 'Patuás únicos', Breach: 'Fenda', Waystones: 'Pedras-guia' }],
    ['ja', { UniqueCharms: 'ユニークチャーム', Breach: 'ブリーチ', Waystones: 'ウェイストーン' }],
    ['en', { UniqueCharms: 'Unique charms', Breach: 'Breach', Waystones: 'Waystones' }],
  ]) {
    setLanguage(language);
    for (const [category, label] of Object.entries(labels)) {
      for (const feedLabel of [undefined, 'Label do feed']) {
        const rows = startupChecks({ health: {}, prices: { categories: [{ category, label: feedLabel }] } }, null);
        assert.ok(rows.find(({ id }) => id === `price:${category}`).label.startsWith(label), category);
      }
    }
  }
});

test('synthetic loot labels are localized, including legacy payloads', async () => {
  const draw = await renderer({
    Loot: 'dashboard/LootPanel.vue',
    Drops: 'dashboard/MapDrops.vue',
  });
  const items = [
    {
      id: 'unique_unidentified',
      name: 'Único a confirmar',
      category: 'Únicos',
      quantity: 1,
      total: 0,
    },
    {
      id: 'unique:Headhunter',
      name: 'Headhunter',
      category: 'Únicos',
      quantity: 1,
      total: 2,
    },
    {
      id: 'tablet:breach',
      name: 'Breach Tablet',
      category: 'Tábuas',
      quantity: 1,
      total: 1,
    },
  ];
  for (const [language, pending, uniques, tablets] of [
    ['en', 'Unconfirmed unique', 'Uniques', 'Tablets'],
    ['ja', '名前未確定のユニークアイテム', 'ユニーク', '石板'],
    ['pt-BR', 'Único a confirmar', 'Únicos', 'Tábuas'],
  ]) {
    for (const rows of [
      items,
      items.map((item, i) => ({
        ...item,
        category: i < 2 ? 'Uniques' : 'Tablets',
      })),
    ]) {
      const loot = await draw('Loot', { items: rows }, language);
      assert.ok(loot.text.includes(pending), loot.text);
      assert.ok(loot.text.includes(`${uniques} `), loot.text);
      assert.ok(loot.text.includes('Headhunter'), loot.text);
      const drops = await draw(
        'Drops',
        {
          maps: [
            {
              area: 'MapPit',
              area_name: 'Pit',
              runs: 3,
              loot_per_map: 3,
              items: rows,
              others: { value_per_map: 0 },
            },
          ],
        },
        language,
      );
      assert.ok(drops.text.includes(pending), drops.text);
      assert.ok(drops.text.includes(`Breach Tablet ${tablets}`), drops.text);
    }
  }
});

test('the session receipt localizes an unconfirmed unique when it is the only drop', async () => {
  const draw = await renderer({ Receipt: 'dashboard/SessionReceipt.vue' });
  const receipt = {
    session: { id: 1, name: 'Farm' },
    compare: {},
    top_drop: { name: 'Único a confirmar', quantity: 1, total: 0 },
  };
  const { text } = await draw('Receipt', { receipt }, 'en');
  assert.match(text, /Unconfirmed unique/);
});

test('the session picker localizes generated names and preserves literal names', async () => {
  const draw = await renderer({ Header: 'dashboard/DashboardHeader.vue' });
  const started_at = '2026-12-02T16:19:00';
  const props = {
    live: { session_info: { id: 1, name: '', started_at, name_kind: 'date' } },
    statusText: '',
    view: 'maps',
    session: 'active',
    range: 'session',
    otherSessions: [
      { id: 2, name: '02/12 16:19', started_at },
      { id: 3, name: 'Bit farm' },
      { id: 4, name: '', started_at, name_kind: 'previous' },
    ],
  };
  for (const [language, name, previous] of [
    ['en', /12\/02.*04:19 PM/, 'Earlier'],
    ['ja', /12\/02.*16:19/, '以前のセッション'],
    ['pt-BR', /02\/12.*16:19/, 'Anterior'],
  ]) {
    const { html } = await draw('Header', props, language);
    assert.match(html.match(/<option[^>]*value="active"[^>]*>(.*?)<\/option>/)[1], name);
    assert.match(html, /<option[^>]*value="2"[^>]*>02\/12 16:19<\/option>/);
    assert.match(html, /<option[^>]*value="3"[^>]*>Bit farm<\/option>/);
    assert.equal(html.match(/<option[^>]*value="4"[^>]*>(.*?)<\/option>/)[1], previous);
  }
});

test('the Japanese loot hint renders without an ellipsis or no-wrap class', async () => {
  const draw = await renderer({ Loot: 'dashboard/LootPanel.vue' });
  const { html } = await draw(
    'Loot',
    {
      items: [
        {
          id: 'divine',
          name: 'Divine Orb',
          category: 'Currency',
          quantity: 1,
          total: 1,
        },
      ],
    },
    'ja',
  );
  const hintClass = html.match(/<span(?: class="([^"]*)")?>アイテムをクリックすると価値の出所を確認し、価格を提案できます<\/span>/)[1] || '';
  assert.doesNotMatch(hintClass, /\b(?:truncate|whitespace-nowrap|line-clamp-\d+)\b/);
});

test('the full Japanese name of an unnamed unique can wrap beside its badge', async () => {
  const draw = await renderer({ Loot: 'dashboard/LootPanel.vue' });
  const items = [{ id: 'unique_unidentified', name: 'Único a confirmar', category: 'Uniques', quantity: 1, total: 0 }];
  const { html } = await draw('Loot', { items }, 'ja');
  const [, row, title] = html.match(/<div class="([^"]*)"><span class="([^"]*)">名前未確定のユニークアイテム<\/span>/);
  assert.match(row, /\bflex-wrap\b/);
  assert.doesNotMatch(title, /\b(?:truncate|whitespace-nowrap)\b/);
});

test('at 960, 1099 and 1280 px, header controls have a separate row and the status stays whole', async () => {
  const draw = await renderer({ Header: 'dashboard/DashboardHeader.vue' });
  const { setLanguage, t } = await load();
  try {
    for (const lang of ['pt-BR', 'en', 'ja']) {
      setLanguage(lang);
      const statusText = t('engineUi.status.map');
      const { html, text } = await draw(
        'Header',
        {
          live: { alive: true, location: 'map', divine_icon: '/divine.png', league: { id: 'Runes of Aldur' }, session_info: { name: 'T15 Breach' } },
          statusText,
          view: 'maps',
          session: 'active',
          range: 'all',
        },
        lang,
      );
      const [, header] = html.match(/^<header class="([^"]+)"/);
      assert.match(header, /\bgrid-cols-\[minmax\(0,1fr\)_auto\]/, `${lang}: brand and actions must have their own tracks`);
      const [, primary] = html.match(/<div class="([^"]+)"[^>]*><img[^>]+>/);
      const [, navigation] = html.match(/<div class="([^"]+)"[^>]*><div[^>]+role="tablist"/);
      const [, actions] = html.match(/<div class="([^"]+)"[^>]*><button[^>]+data-guide="strategies"/);
      const [, strategy] = html.match(/<button class="([^"]+)"[^>]+data-guide="strategies"/);
      const status = html.match(/<span\b[^>]*>[^<>]*<\/span>/g)?.find((span) => span.endsWith(`>${statusText}</span>`));
      assert.ok(text.includes(statusText) && status && !status.includes('sr-only'), `${lang} full status must be visible`);
      assert.match(navigation, /\bcol-span-2\b/);
      assert.match(navigation, /\brow-start-2\b/);
      assert.match(navigation, /\boverflow-x-auto\b/);
      assert.match(actions, /\brow-start-1\b/);
      assert.match(primary, /\bmin-w-0\b/);
      assert.match(strategy, /\bwhitespace-nowrap\b/);

      // Bound the text at the rendered font size, allowing full-em CJK glyphs.
      const width = (label, pixels) => [...label].reduce((sum, glyph) => sum + pixels * (/[^\u0000-\u024f]/.test(glyph) ? 1 : 0.7), 0);
      const brand = 18 + 16 + width('TrueDiv', 14) + width(statusText, 11) + 56;
      const strategyWidth = width(t('dashboard.dashboardHeader.strategies'), 13) + 48;
      const overlayWidth = Math.max(width(t('dashboard.overlayToggle.showOverlay'), 12), width(t('dashboard.overlayToggle.hideOverlay'), 12)) + 38;
      const tabs = ['dashboard.maps.title', 'dashboard.viewTabs.statistics', 'dashboard.tabs.drops'];
      const ranges = ['dashboard.ranges.today', 'dashboard.ranges.week', 'dashboard.ranges.month', 'dashboard.ranges.all'];
      const controls = [...tabs, ...ranges].reduce((sum, key) => sum + width(t(key), 13) + 24, 0) + 200 + 40;
      const desktopAt = Number(header.match(/min-\[(\d+)px\]:grid-cols-/)[1]);
      for (const viewport of [960, 1099, 1280]) {
        assert.ok(viewport < desktopAt, `${lang} needs both header rows at ${viewport}px`);
        const icons = viewport >= 1280 ? 6 : 5;
        const buttons = strategyWidth + overlayWidth + icons * 32 + (icons + 1) * 4 + 4;
        assert.ok(brand + buttons + 12 <= viewport - 24, `${lang} brand, status and actions fit at ${viewport}px`);
        assert.ok(controls <= viewport - 24, `${lang} navigation controls fit at ${viewport}px`);
      }
    }
  } finally {
    setLanguage('pt-BR');
  }
});

function gridWidths(tracks, space) {
  const fraction = space / tracks.reduce((sum, track) => sum + track.fraction, 0);
  const fixed = tracks.find((track) => track.minimum > fraction * track.fraction);
  if (!fixed) return tracks.map((track) => track.fraction * fraction);
  const rest = gridWidths(
    tracks.filter((track) => track !== fixed),
    space - fixed.minimum,
  );
  return tracks.map((track) => (track === fixed ? fixed.minimum : rest.shift()));
}

test('all Maps columns fit their headers and values without horizontal scroll at 1280 and 1099 px', async () => {
  const interval = globalThis.setInterval;
  globalThis.setInterval = (...args) => interval(...args).unref();
  let draw;
  let dashboard;
  try {
    draw = await renderer({ Dashboard: 'dashboard/Dashboard.vue', Maps: 'dashboard/MapLog.vue' });
    dashboard = (await draw('Dashboard', {})).html;
  } finally {
    globalThis.setInterval = interval;
  }
  const padding = Number(dashboard.match(/<main[^>]+class="[^"]*\bp-(\d+)/)[1]) * 4;
  const [, left, right, gap] = dashboard.match(/grid-cols-\[minmax\(0,([\d.]+)fr\)_minmax\(0,([\d.]+)fr\)\] gap-(\d+)/).map(Number);
  const runs = [
    {
      name: 'Seepage',
      seed: 1,
      started_at: '2026-12-02T23:20:00',
      seconds: 5025,
      state: 'confirmed',
      entries: 2,
      deaths: 1,
      loot_divine: 0.00012345,
      cost_divine: 1.25,
      profit_divine: 99.99,
    },
    {
      name: 'Pit',
      seed: 2,
      started_at: '2026-12-02T23:30:00',
      seconds: 11,
      state: 'waiting',
      active: true,
      entries: 1,
      deaths: 0,
      cost_divine: 1.25,
    },
  ];
  for (const [viewport, compact] of [
    [1280, false],
    [1099, true],
  ]) {
    // The dashboard and table body can each have a 3 px vertical scrollbar.
    const panel = ((viewport - 2 * padding - 4 * gap - 3) * left) / (left + right);
    for (const [language, duration, rate, amount, hourly] of [
      ['en', 'Duration', 'Div/h in maps', '0.00012', '+71.6'],
      ['pt-BR', 'Duração', 'Div/h em mapa', '0,00012', '+71,6'],
      ['ja', '所要時間', 'マップ内 Div/h', '0.00012', '+71.6'],
    ]) {
      const { html, text } = await draw('Maps', { compact, runs }, language);
      const context = `${viewport}px ${language}`;
      const minWidth = Number(html.match(/min-w-\[(\d+)px\]/)[1]);
      assert.ok(minWidth <= panel, `${context}: ${minWidth}px table scrolls in a ${panel.toFixed(1)}px panel`);
      for (const value of [duration, rate, amount, hourly, '1:23:45']) assert.ok(text.includes(value), `${context}: ${text}`);

      const [, row, columns] = html.match(/<button class="([^"]*grid-cols-\[([^\]]+)\][^"]*)"/);
      const tracks = [...columns.matchAll(/(?:repeat\((\d+),)?minmax\((\d+)(?:px)?,([\d.]+)fr\)\)?/g)].flatMap(([, count, minimum, fraction]) =>
        Array.from({ length: Number(count || 1) }, () => ({ minimum: Number(minimum), fraction: Number(fraction) })),
      );
      assert.equal(tracks.length, compact ? 6 : 8);
      const space = panel - 3 - 8 * Number(row.match(/\bpx-(\d+)/)[1]) - 4 * Number(row.match(/\bgap-([\d.]+)/)[1]) * (tracks.length - 1);
      const numericTracks = tracks.slice(1).map(({ minimum }) => minimum);
      assert.ok(tracks.reduce((sum, { minimum }) => sum + minimum, 0) <= space, `${context}: tracks overflow the row`);
      assert.ok(
        numericTracks.slice(-5).every((width) => width >= 54),
        `${context}: value columns need room for seven mono glyphs`,
      );
      assert.ok(
        numericTracks.slice(0, -5).every((width) => width >= 44),
        `${context}: count headers need room`,
      );
      if (language === 'pt-BR') {
        const widths = gridWidths(tracks, space);
        const pending = html.match(/<span class="text-right text-\[12px\][^"]*" title="[^"]+">([^<]+)<\/span>/)?.[1];
        assert.ok(pending && pending.length * 6.5 <= widths.at(-3), `${context}: "${pending}" exceeds the profit column`);
        if (!compact) assert.ok(widths[1] >= 52, `${context}: Entradas needs at least 52 px`);
      }
    }
  }
});

test('compact Maps metadata stays on one line across times and follows the session clock convention', async () => {
  const draw = await renderer({ Maps: 'dashboard/MapLog.vue' });
  const { setLanguage } = await load();
  const { sessionName } = await import('../overlay/src/dashboard/sessions.js');
  const times = ['00:05', '09:08', '12:13', '23:20'];
  const runs = times.map((time, index) => ({
    name: 'Seepage',
    seed: index + 1,
    started_at: `2026-12-02T${time}:00`,
    area_level: 82,
    league: 'Runes of Aldur',
    league_confirmed: false,
    seconds: 600,
    loot_divine: 1,
    profit_divine: 1,
  }));
  try {
    for (const [language, clocks, mark] of [
      ['en', ['12:05 AM', '09:08 AM', '12:13 PM', '11:20 PM'], 'unconfirmed league'],
      ['pt-BR', times, 'liga não confirmada'],
      ['ja', times, 'リーグ未確認'],
    ]) {
      setLanguage(language);
      const { html } = await draw('Maps', { compact: true, runs, league: { id: 'Runes of Aldur' } }, language);
      const marks = [...html.matchAll(/<span[^>]*\brole="img"[^>]*\baria-label="([^"]+)"[^>]*>\s*<svg/g)];
      assert.equal(marks.filter(([, label]) => label === mark).length, times.length, language);
      const metadata = [...html.matchAll(/<span class="flex [^"]*whitespace-nowrap[^"]*">\s*<span[^>]*>([^<]+)/g)];
      assert.equal(metadata.length, times.length);
      for (const [i, [, content]] of metadata.entries()) {
        assert.ok(content.replace(/\s/g, ' ').includes(clocks[i]), `${language}: ${content}`);
        assert.ok(sessionName({ name_kind: 'date', started_at: runs[i].started_at }).replace(/\s/g, ' ').endsWith(clocks[i]));
      }
    }
  } finally {
    setLanguage('pt-BR');
  }
});

test('system locales, plural rules and formatters support all three languages', async () => {
  const { resolveLanguage, setLanguage, t } = await load();
  const { number, div, date, duration } = await import('../overlay/src/format.js');
  for (const [system, language, decimal, when, votes] of [
    ['pt-PT', 'pt-BR', '1.234,5', '02/01/2026', ['0 votos', '1 voto', '2 votos']],
    ['en-GB', 'en', '1,234.5', '01/02/2026', ['0 votes', '1 vote', '2 votes']],
    ['ja-JP', 'ja', '1,234.5', '2026/01/02', ['0票', '1票', '2票']],
  ]) {
    assert.equal(resolveLanguage(system), language);
    setLanguage(language);
    assert.equal(number(1234.5), decimal);
    assert.equal(div(1.25), language === 'pt-BR' ? '1,25' : '1.25');
    assert.equal(
      date('2026-01-02T03:04:05Z', {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        timeZone: 'UTC',
      }),
      when,
    );
    assert.equal(duration(65), '01:05');
    assert.deepEqual(
      [0, 1, 2].map((count) => t('prices.votes', { count })),
      votes,
    );
  }
  assert.equal(resolveLanguage('de-DE'), 'en');
});

test('overlay, dashboard and settings render in all three languages without raw keys', async () => {
  await load();
  const interval = globalThis.setInterval;
  globalThis.setInterval = (...args) => interval(...args).unref();
  try {
    const draw = await renderer({
      Overlay: 'App.vue',
      Dashboard: 'dashboard/Dashboard.vue',
      Settings: 'dashboard/SettingsModal.vue',
      RecordStatus: 'dashboard/ReadingRecordStatus.vue',
    });
    for (const [language, settings, appearance, pendingLabel] of [
      ['pt-BR', 'Configurações', 'Aparência', 'Prévias de leitura aguardando exclusão: 2'],
      ['en', 'Settings', 'Appearance', 'Reading previews pending deletion: 2'],
      ['ja', '設定', '外観', '削除待ちの読み取りプレビュー：2 件'],
    ]) {
      const pending = await draw('RecordStatus', { live: { reading_previews_pending: 2 } }, language);
      assert.match(pending.html, /role="status"/);
      assert.ok(pending.text.includes(pendingLabel), language);
      const clear = await draw('RecordStatus', { live: { reading_previews_pending: 0 } }, language);
      assert.doesNotMatch(clear.html, /role="status"/);
      for (const view of ['Overlay', 'Dashboard', 'Settings']) {
        const { html, text } = await draw(view, {}, language);
        assert.doesNotMatch(html, /\b(?:overlay|dashboard|settings|common|prices|engine|electron)(?:\.[a-z][\w-]*)+\b/);
        if (view === 'Settings') {
          assert.ok(text.includes(settings), language);
          assert.ok(text.includes(appearance), language);
          for (const name of ['Português (Brasil)', 'English', '日本語']) assert.ok(text.includes(name), name);
        }
      }
    }
  } finally {
    globalThis.setInterval = interval;
  }
});
