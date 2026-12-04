const { LANGUAGES, resolveLanguage, translate } = require('../src/i18n/core.js');

let language = 'pt-BR';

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

module.exports = { LANGUAGES, resolveLanguage, setLanguage, getLanguage, setMissingTranslationLogger, t };
