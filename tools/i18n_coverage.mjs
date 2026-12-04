import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { PLACEHOLDER } from '../overlay/src/i18n/core.js';
import { DEFAULT_LANGUAGE, languageRegistry } from '../overlay/src/i18n/languages.js';

const forms = (value) => (typeof value === 'string' ? { text: value } : (value ?? {}));
const placeholdersOf = (text) => [...new Set([...text.matchAll(PLACEHOLDER)].map(([, name]) => name))].sort();
const hasText = (value) => typeof value === 'string' && value.trim().length > 0;

export function coverageReport(registry = languageRegistry) {
  const english = registry.find(({ code }) => code === DEFAULT_LANGUAGE).catalog;
  const keys = Object.keys(english).sort();
  return registry.map(({ code, complete, catalog }) => {
    const missing = [];
    const identical = [];
    const placeholders = [];
    const extra = Object.keys(catalog).filter((key) => !Object.hasOwn(english, key)).sort();
    for (const key of keys) {
      const translated = forms(Object.hasOwn(catalog, key) ? catalog[key] : undefined);
      const original = forms(english[key]);
      const expected = placeholdersOf(original.other ?? original.text ?? '');
      if (!hasText(translated.text ?? translated.other) || Object.values(translated).some((value) => !hasText(value))) missing.push(key);
      for (const [category, text] of Object.entries(translated)) {
        if (!hasText(text)) continue;
        const reference = original[category] ?? original.other ?? original.text ?? '';
        const formKey = category === 'text' ? key : `${key}.${category}`;
        const actual = placeholdersOf(text);
        if (expected.join(',') !== actual.join(',')) placeholders.push({ key: formKey, expected, actual });
        if (code !== DEFAULT_LANGUAGE && text === reference) identical.push(formKey);
      }
    }
    return { code, complete, missing, extra, placeholders, identical };
  });
}

export function hasCoverageErrors({ complete, missing, extra, placeholders }) {
  return (complete && missing.length > 0) || extra.length > 0 || placeholders.length > 0;
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  const report = coverageReport();
  for (const { code, complete, missing, extra, placeholders, identical } of report) {
    console.log(`${code} (${complete ? 'complete' : 'partial'})`);
    console.log(`  Missing (${missing.length}): ${missing.join(', ')}`);
    console.log(`  Extra (${extra.length}): ${extra.join(', ')}`);
    console.log(`  Placeholder mismatches (${placeholders.length})`);
    for (const { key, expected, actual } of placeholders) console.log(`    ${key}: expected {${expected}}, found {${actual}}`);
    console.log(`  Identical to English, warning (${identical.length}): ${identical.join(', ')}`);
  }
  if (report.some(hasCoverageErrors)) process.exitCode = 1;
}
