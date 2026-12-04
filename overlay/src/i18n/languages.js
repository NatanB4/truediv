import ptBR from './pt-BR.js';
import en from './en.js';
import ja from './ja.js';

export const DEFAULT_LANGUAGE = 'en';
export const LEGACY_LANGUAGE = 'pt-BR';

export const languageRegistry = [
  { code: LEGACY_LANGUAGE, nativeName: 'Português (Brasil)', windowsLocales: ['pt'], fallback: null, complete: true, catalog: ptBR },
  { code: DEFAULT_LANGUAGE, nativeName: 'English', windowsLocales: ['en'], fallback: LEGACY_LANGUAGE, complete: true, catalog: en },
  { code: 'ja', nativeName: '日本語', windowsLocales: ['ja'], fallback: LEGACY_LANGUAGE, complete: true, feedSeparator: '、', catalog: ja },
];
