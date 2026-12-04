const { LANGUAGES, resolveLanguage, translate } = require('../src/i18n/core.js');

const { DEFAULT_LANGUAGE, LEGACY_LANGUAGE } = require('../src/i18n/languages.js');

let language = LEGACY_LANGUAGE;

function setLanguage(value) {
  if (LANGUAGES.includes(value)) language = value;
}

const getLanguage = () => language;
let logMissing;
function setMissingTranslationLogger(logger) {
  logMissing = logger;
}

function t(key, params) {
  return translate(language, key, params, logMissing);
}

module.exports = { DEFAULT_LANGUAGE, LEGACY_LANGUAGE, LANGUAGES, resolveLanguage, setLanguage, getLanguage, setMissingTranslationLogger, t };
