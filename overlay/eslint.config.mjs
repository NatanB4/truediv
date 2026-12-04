import js from '@eslint/js';
import pluginVue from 'eslint-plugin-vue';
import eslintConfigPrettier from 'eslint-config-prettier/flat';
import globals from 'globals';

// Minimal rules: only real errors (undefined variables, unused imports, syntax).
export default [
  { ignores: ['dist/**', 'node_modules/**', 'release/**'] },
  js.configs.recommended,
  ...pluginVue.configs['flat/essential'],
  { files: ['src/**/*.{js,vue}', 'vite.config.js'], languageOptions: { globals: globals.browser } },
  { rules: { 'vue/multi-word-component-names': 'off', 'no-unused-vars': 'warn' } },
  { files: ['electron/**/*.cjs', 'installer/**/*.cjs'], languageOptions: { sourceType: 'commonjs', globals: globals.node } },
  { files: ['lint-staged.config.mjs'], languageOptions: { globals: globals.node } },
  // Finally, disable style rules that would conflict with Prettier.
  eslintConfigPrettier,
];
