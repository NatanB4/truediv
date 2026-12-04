import { shallowRef } from 'vue';
import { LANGUAGES, pluralCategory, resolveLanguage, translate } from './core.js';
import { LEGACY_LANGUAGE } from './languages.js';

export { LANGUAGES, resolveLanguage };
export { displayNumber } from './core.js';
export function initialRendererLanguage() {
  const browser = globalThis.window;
  return resolveLanguage(browser?.truediv?.initialLanguage ?? browser?.truediv?.systemLocale ?? browser?.navigator?.language ?? LEGACY_LANGUAGE);
}

export const language = shallowRef(initialRendererLanguage());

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
