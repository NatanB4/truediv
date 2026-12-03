// lint-staged: só os arquivos staged. Os globs valem a partir desta pasta (overlay/);
// "../" alcança os .py da raiz. As tarefas rodam em overlay/ com caminhos absolutos.
import { existsSync } from 'node:fs';

// ruff da .venv do projeto (requirements-dev.txt); sem .venv, o python do PATH.
const venv = process.platform === 'win32' ? '../.venv/Scripts/python.exe' : '../.venv/bin/python';
const python = existsSync(venv) ? venv : 'python';
const quote = (file) => `"${file}"`;

export default {
  // ESLint antes do Prettier, como a documentação do Prettier recomenda.
  '*.{vue,js,mjs,cjs}': ['eslint --fix', 'prettier --write'],
  '*.{css,json,html}': 'prettier --write',
  '../**/*.py': (files) => `${python} -m ruff check --fix ${files.map(quote).join(' ')}`,
};
