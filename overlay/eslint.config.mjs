import js from '@eslint/js';
import pluginVue from 'eslint-plugin-vue';
import eslintConfigPrettier from 'eslint-config-prettier/flat';
import globals from 'globals';

// Regras mínimas: só erros reais (variável inexistente, import não usado, sintaxe).
export default [
  { ignores: ['dist/**', 'node_modules/**', 'release/**'] },
  js.configs.recommended,
  ...pluginVue.configs['flat/essential'],
  { files: ['src/**/*.{js,vue}', 'vite.config.js'], languageOptions: { globals: globals.browser } },
  { rules: { 'vue/multi-word-component-names': 'off', 'no-unused-vars': 'warn' } },
  { files: ['electron/**/*.cjs', 'installer/**/*.cjs'], languageOptions: { sourceType: 'commonjs', globals: globals.node } },
  { files: ['lint-staged.config.mjs'], languageOptions: { globals: globals.node } },
  // Por último: desliga as regras de estilo que brigariam com o Prettier.
  eslintConfigPrettier,
];
