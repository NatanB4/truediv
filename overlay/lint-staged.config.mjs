// lint-staged: staged files only. Globs are relative to this directory (overlay/);
// "../" reaches the root .py files. Tasks run in overlay/ with absolute paths.
import { existsSync } from 'node:fs';

// ruff from the project's .venv (requirements-dev.txt); without .venv, use Python from PATH.
const venv = process.platform === 'win32' ? '../.venv/Scripts/python.exe' : '../.venv/bin/python';
const python = existsSync(venv) ? venv : 'python';
const quote = (file) => `"${file}"`;

export default {
  // Run ESLint before Prettier, as Prettier's documentation recommends.
  '*.{vue,js,mjs,cjs}': ['eslint --fix', 'prettier --write'],
  '*.{css,json,html}': 'prettier --write',
  '../**/*.py': (files) => `${python} -m ruff check --fix ${files.map(quote).join(' ')}`,
};
