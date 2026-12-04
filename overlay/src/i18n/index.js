import { shallowRef } from 'vue';
import { LANGUAGES, pluralCategory, resolveLanguage, translate } from './core.js';

export { LANGUAGES, resolveLanguage };
export { displayNumber } from './core.js';
export const language = shallowRef(
  resolveLanguage(globalThis.window?.truediv?.initialLanguage ?? globalThis.window?.truediv?.systemLocale ?? globalThis.window?.navigator?.language ?? 'pt-BR'),
);

export function setLanguage(locale) {
  language.value = resolveLanguage(locale);
}

const logMissing = (locale, key) => console.warn('[i18n] Missing translation', locale, key);

export function t(key, params) {
  return translate(language.value, key, params, import.meta.env?.DEV ? logMissing : undefined);
}

export function isSingular(count) {
  return pluralCategory(language.value, count) === 'one';
}
