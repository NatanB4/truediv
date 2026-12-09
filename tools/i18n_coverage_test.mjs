import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import { languageRegistry } from '../overlay/src/i18n/languages.js';
import { REASONS, reasonText } from '../overlay/src/confidence.js';
import { language, setLanguage, t } from '../overlay/src/i18n/index.js';
import { coverageReport, hasCoverageErrors } from './i18n_coverage.mjs';
import { renderer } from './render_kit.mjs';

const require = createRequire(import.meta.url);
const { asarProblems, requiredI18nFiles } = require('../overlay/installer/check-package.cjs');

const fake = {
  code: 'xx',
  nativeName: 'Test language',
  windowsLocales: ['xx'],
  fallback: 'en',
  complete: false,
  catalog: {
    'settings.title': 'Test settings',
    'settings.language.label': ' ',
    'common.duration.seconds': 'Test {seconds}',
    'common.duration.minutes': '{minutes} min',
  },
};

test('registered dictionaries meet the English key and placeholder contract', () => {
  const report = coverageReport();
  assert.ok(report.every((locale) => !hasCoverageErrors(locale)), JSON.stringify(report.filter(hasCoverageErrors), null, 2));
});

test('each confidence reason has overlay and reading-report text in every complete language', (testContext) => {
  const { issueSummary } = require('../overlay/electron/reading-report.cjs');
  const electron = require('../overlay/electron/i18n.cjs');
  const previous = language.value;
  const previousElectron = electron.getLanguage();
  testContext.after(() => {
    setLanguage(previous);
    electron.setLanguage(previousElectron);
  });
  for (const locale of languageRegistry.filter(({ complete }) => complete)) {
    setLanguage(locale.code);
    electron.setLanguage(locale.code);
    for (const code of Object.keys(REASONS)) {
      const key = `readingReport.confidence.${code}`;
      assert.ok(locale.catalog[key], `${locale.code} ${code}`);
      assert.notEqual(t(key), key);
      assert.equal(issueSummary({ confidence: { flags: [code] } }).fields.flags, locale.catalog[key]);
      for (const count of [1, 2]) assert.doesNotMatch(reasonText({ code, count }), /^\w+$|\{|common\./);
    }
  }
});

test('a partial registered language appears in Settings, falls back to English and is accepted in app.asar', async () => {
  const registry = [...languageRegistry, fake];
  const partial = coverageReport(registry).find(({ code }) => code === fake.code);
  assert.ok(partial.missing.includes('settings.language.search'));
  assert.ok(partial.missing.includes('settings.language.label'));
  assert.ok(partial.identical.includes('common.duration.minutes'));
  assert.equal(hasCoverageErrors(partial), false);
  assert.equal(hasCoverageErrors({ ...partial, complete: true }), true);

  const english = languageRegistry.find(({ code }) => code === 'en').catalog;
  const draw = await renderer({ Settings: 'dashboard/SettingsModal.vue' }, [
    {
      name: 'test-language',
      transform(source, id) {
        if (id.replaceAll('\\', '/').endsWith('/src/i18n/languages.js')) return `${source}\nlanguageRegistry.push(${JSON.stringify(fake)});`;
      },
    },
  ]);
  const { html, text } = await draw('Settings', {}, 'xx-ZZ');
  assert.match(html, /<option[^>]*value="xx"[^>]*lang="xx"[^>]*>Test language<\/option>/);
  assert.match(text, /Test settings/);
  assert.ok(text.includes(english['settings.language.label']));
  assert.ok(text.includes('Appearance'));
  assert.doesNotMatch(html, /settings\.language\.label/);

  const files = ['electron/main.cjs', 'electron/preload.cjs', 'electron/icon.png', 'dist/index.html', ...requiredI18nFiles(registry)].map((name) => ({
    name,
    entry: {},
  }));
  files.push({ name: 'src/i18n/xx/settings.js', entry: {} });
  assert.deepEqual(asarProblems(files, registry), []);
  assert.ok(asarProblems(files).includes('sobra no app.asar: src/i18n/xx/settings.js'));
  assert.deepEqual(asarProblems(files.filter(({ name }) => name !== 'src/i18n/xx.js'), registry), ['falta no app.asar: src/i18n/xx.js']);
});

test('English plural forms agree on the placeholders callers supply', () => {
  const registry = languageRegistry.map((entry) =>
    entry.code === 'en'
      ? { ...entry, catalog: { ...entry.catalog, 'common.count.maps': { one: 'A map', other: '{count} maps' } } }
      : entry,
  );
  const english = coverageReport(registry).find(({ code }) => code === 'en');
  assert.deepEqual(english.placeholders, [{ key: 'common.count.maps.one', expected: ['count'], actual: [] }]);
  assert.equal(hasCoverageErrors(english), true);
});

test('extra keys and placeholder mismatches fail even for partial languages', () => {
  const catalog = {
    ...fake.catalog,
    'common.duration.seconds': 'Test {wrong}',
    'common.count.maps': { other: '{wrong} maps' },
    'settings.invalid': 'Extra',
  };
  const partial = coverageReport([...languageRegistry, { ...fake, catalog }]).at(-1);
  assert.deepEqual(partial.extra, ['settings.invalid']);
  assert.deepEqual(partial.placeholders, [
    { key: 'common.count.maps.other', expected: ['count'], actual: ['wrong'] },
    { key: 'common.duration.seconds', expected: ['seconds'], actual: ['wrong'] },
  ]);
  assert.equal(hasCoverageErrors({ ...partial, extra: [] }), true);
  assert.equal(hasCoverageErrors({ ...partial, placeholders: [] }), true);
});
