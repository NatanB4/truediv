import ptBR from './pt-BR.js';
import en from './en.js';
import ja from './ja.js';

const catalogs = { 'pt-BR': ptBR, en, ja };
export const LANGUAGES = Object.keys(catalogs);
const numbers = Object.fromEntries(LANGUAGES.map((language) => [language, new Intl.NumberFormat(language)]));
const plurals = Object.fromEntries(LANGUAGES.map((language) => [language, new Intl.PluralRules(language)]));

export function resolveLanguage(locale) {
  const tag = String(locale ?? '').toLowerCase();
  if (tag.startsWith('pt')) return 'pt-BR';
  if (tag.startsWith('ja')) return 'ja';
  return 'en';
}

export function pluralCategory(language, count) {
  return count === 0 ? 'other' : plurals[language].select(count);
}

const displayValue = Symbol('display number');
export const displayNumber = (value) => ({ [displayValue]: value });

export function translate(language, key, params = {}, onMissing) {
  const catalog = catalogs[language];
  const translated = catalog && Object.hasOwn(catalog, key) ? catalog[key] : undefined;
  if (translated === undefined) onMissing?.(language, key);
  const messageLocale = translated === undefined ? 'pt-BR' : language;
  const message = translated ?? (Object.hasOwn(ptBR, key) ? ptBR[key] : undefined);
  if (message === undefined) return '—';
  const form =
    typeof message === 'string'
      ? message
      : (message[params.count === 0 && Object.hasOwn(message, 'zero') ? 'zero' : pluralCategory(messageLocale, params.count)] ?? message.other);
  return form.replace(/\{(\w+)\}/g, (placeholder, name) => {
    const value = params[name];
    const format = numbers[language] ?? numbers['pt-BR'];
    if (value && typeof value === 'object' && Object.hasOwn(value, displayValue)) return format.format(value[displayValue]);
    if (name === 'count' && typeof message !== 'string' && typeof value === 'number') return format.format(value);
    return value ?? placeholder;
  });
}
