import assert from 'node:assert/strict';
import { test } from 'node:test';
import { renderer } from './render_kit.mjs';

const load = () => import('../overlay/src/i18n/index.js');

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
    assert.equal(date('2026-01-02T03:04:05Z', { year: 'numeric', month: '2-digit', day: '2-digit', timeZone: 'UTC' }), when);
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
    const draw = await renderer({ Overlay: 'App.vue', Dashboard: 'dashboard/Dashboard.vue', Settings: 'dashboard/SettingsModal.vue' });
    for (const [language, settings, appearance] of [
      ['pt-BR', 'Configurações', 'Aparência'],
      ['en', 'Settings', 'Appearance'],
      ['ja', '設定', '外観'],
    ]) {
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
