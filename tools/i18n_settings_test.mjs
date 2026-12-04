import assert from 'node:assert/strict';
import { test } from 'node:test';
import { nextTick } from '../overlay/node_modules/vue/index.mjs';

test('settings search accepts catalog aliases and localized game terms', async (context) => {
  const { language: activeLanguage, setLanguage } = await import('../overlay/src/i18n/index.js');
  const { searchSettings } = await import('../overlay/src/dashboard/settings/settingsIndex.js');
  const previous = activeLanguage.value;
  context.after(() => setLanguage(previous));

  for (const [language, hideout, divine, exalted] of [
    ['pt-BR', 'refúgio', 'orbe divino', 'orbe exaltado'],
    ['ja', '隠れ家', '神のオーブ', '高貴なオーブ'],
  ]) {
    setLanguage(language);
    for (const [id, queries] of [
      ['sessions-pause', ['hideout', hideout, `hideout ${hideout}`]],
      ['prices-status', ['divine', 'exalted', divine, exalted, `divine ${divine}`, `exalted ${exalted}`]],
    ]) {
      for (const query of queries) {
        assert.ok(searchSettings(query).some((entry) => entry.id === id), `${language}: ${query} → ${id}`);
      }
    }
  }
});

test('legacy language migration preserves visual choices and keeps Portuguese', async () => {
  let saved = JSON.stringify({ defaultsVersion: 1, opacity: 0.62, theme: 'original', fontScale: 1.4 });
  globalThis.localStorage = { getItem: () => saved, setItem: (_key, value) => (saved = value) };
  globalThis.window = { truediv: { systemLocale: 'ja-JP' }, addEventListener() {} };
  const { useSettings } = await import('../overlay/src/settings.js?languageMigration');
  const settings = useSettings();
  assert.equal(settings.value.language, 'pt-BR');
  assert.equal(settings.value.opacity, 0.62);
  assert.equal(settings.value.theme, 'original');
  assert.equal(settings.value.fontScale, 1.4);
  assert.equal(JSON.parse(saved).defaultsVersion, 3);
});

test('both v2 branches gain the missing preference and keep their existing choice', async () => {
  const cases = [
    [{ mascotMode: 'on', showMascot: false, mascotFirstSessionEnded: true, _at: { mascotMode: 1 } }, 'pt-BR', 'on'],
    [{ language: 'ja', showMascot: false, _at: { language: 1 } }, 'ja', 'off'],
  ];
  for (const [i, [prior, language, mascotMode]] of cases.entries()) {
    let saved = JSON.stringify({ defaultsVersion: 2, ...prior });
    globalThis.localStorage = { getItem: () => saved, setItem: (_key, value) => (saved = value) };
    globalThis.window = { truediv: { systemLocale: 'en-US' }, addEventListener() {} };
    const { useSettings } = await import(`../overlay/src/settings.js?v2Branch=${i}`);
    const settings = useSettings().value;
    assert.equal(settings.language, language);
    assert.equal(settings.mascotMode, mascotMode);
    assert.equal(settings.mascotFirstSessionEnded, prior.mascotFirstSessionEnded ?? false);
    assert.deepEqual(JSON.parse(saved), {
      ...prior,
      defaultsVersion: 3,
      language,
      mascotMode,
      _at: { language: 1, mascotMode: 1, defaultsVersion: 1 },
    });
  }
});

test('a language change updates both replicas and the active translator without a storage echo', async () => {
  const { t } = await import('../overlay/src/i18n/index.js');
  let saved = JSON.stringify({ defaultsVersion: 3, language: 'pt-BR' });
  let writes = 0;
  const listeners = [];
  globalThis.localStorage = {
    getItem: () => saved,
    setItem: (_key, value) => {
      saved = value;
      writes += 1;
    },
  };
  globalThis.window = { addEventListener: (_type, fn) => listeners.push(fn) };
  const { useSettings: left } = await import('../overlay/src/settings.js?overlayLanguage');
  const { useSettings: right } = await import('../overlay/src/settings.js?dashboardLanguage');
  const overlay = left();
  const dashboard = right();
  dashboard.value.language = 'ja';
  await nextTick();
  assert.equal(JSON.parse(saved).language, 'ja');
  listeners[0]({ key: 'truediv.settings', newValue: saved });
  await nextTick();
  assert.equal(overlay.value.language, 'ja');
  assert.equal(t('settings.language.label'), '言語');
  assert.equal(writes, 1);
});

test('only a new installation chooses the preferred system language', async () => {
  let saved = null;
  globalThis.localStorage = { getItem: () => saved, setItem: (_key, value) => (saved = value) };
  globalThis.window = { truediv: { systemLocale: 'ja-JP' }, addEventListener() {} };
  const { useSettings } = await import('../overlay/src/settings.js?newLanguage');
  assert.equal(useSettings().value.language, 'ja');
  assert.equal(JSON.parse(saved).language, 'ja');
  assert.equal(JSON.parse(saved).mascotMode, 'guide');
  assert.equal(JSON.parse(saved).defaultsVersion, 3);
});
