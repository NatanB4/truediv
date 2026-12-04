import { DEFAULT_LANGUAGE, LEGACY_LANGUAGE, languageRegistry } from './languages.js';

const registered = new Map(languageRegistry.map((entry) => [entry.code, entry]));
export const LANGUAGES = [...registered.keys()];
const numbers = Object.fromEntries(LANGUAGES.map((language) => [language, new Intl.NumberFormat(language)]));
const plurals = Object.fromEntries(LANGUAGES.map((language) => [language, new Intl.PluralRules(language)]));

export function resolveLanguage(locale) {
  const tag = String(locale ?? '').toLowerCase();
  const exact = languageRegistry.find(({ code }) => code.toLowerCase() === tag);
  return exact?.code ?? languageRegistry.find(({ windowsLocales }) => windowsLocales.some((prefix) => tag.startsWith(prefix)))?.code ?? DEFAULT_LANGUAGE;
}

export function pluralCategory(language, count) {
  return count === 0 ? 'other' : plurals[language].select(count);
}

const displayValue = Symbol('display number');
export const displayNumber = (value) => ({ [displayValue]: value });
export const PLACEHOLDER = /\{(\w+)\}/g;

function lookup(locale, key, count) {
  const entry = registered.get(locale);
  if (!entry || !Object.hasOwn(entry.catalog, key)) return;
  const message = entry.catalog[key];
  if (typeof message === 'string') return message.trim() ? { form: message, plural: false } : undefined;
  if (!message || typeof message !== 'object') return;
  const category = count === 0 && Object.hasOwn(message, 'zero') ? 'zero' : pluralCategory(locale, count);
  const form = message[category] ?? message.other;
  if (typeof form === 'string' && form.trim()) return { form, plural: true };
}

export function translate(language, key, params = {}, onMissing) {
  const entry = registered.get(language);
  let message = lookup(language, key, params.count);
  if (!message) {
    onMissing?.(language, key);
    message = lookup(entry ? entry.fallback : LEGACY_LANGUAGE, key, params.count);
  }
  if (!message) return '—';
  const format = numbers[language] ?? numbers[LEGACY_LANGUAGE];
  return message.form.replace(PLACEHOLDER, (placeholder, name) => {
    const value = params[name];
    if (value && typeof value === 'object' && Object.hasOwn(value, displayValue)) return format.format(value[displayValue]);
    if (name === 'count' && message.plural && typeof value === 'number') return format.format(value);
    return value ?? placeholder;
  });
}
