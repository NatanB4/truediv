// Compare changed JavaScript and Vue files against HEAD, ignoring comment text.
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(new URL('../overlay/package.json', import.meta.url));
const espree = require('espree');
const vueParser = require('vue-eslint-parser');
const CssInput = require('postcss/lib/input');
const tokenizeCss = require('postcss/lib/tokenize');
const root = fileURLToPath(new URL('..', import.meta.url));
const checker = 'tools/check_comment_translation.mjs';
const options = { ecmaVersion: 'latest', sourceType: 'module', tokens: true, comment: true, range: true };
const excluded = /^(?:tools\/release|overlay\/(?:node_modules|dist))\//;

function git(...args) {
  return execFileSync('git', args, { cwd: root, encoding: 'utf8' });
}

function styleComments(source, blocks) {
  const comments = [];
  for (const block of blocks) {
    if (block.type !== 'VElement' || block.name !== 'style' || !block.endTag) continue;
    const start = block.startTag.range[1];
    const css = source.slice(start, block.endTag.range[0]);
    const tokenizer = tokenizeCss(new CssInput(css));
    while (!tokenizer.endOfFile()) {
      const [kind, , first, last] = tokenizer.nextToken();
      if (kind === 'comment') comments.push({ type: 'CSSComment', range: [start + first, start + last + 1] });
    }
  }
  return comments;
}

export function parseSource(source, path) {
  if (!path.endsWith('.vue')) {
    const ast = espree.parse(source, { ...options, sourceType: path.endsWith('.cjs') ? 'commonjs' : 'module' });
    return { tokens: ast.tokens, comments: ast.comments };
  }
  const { ast, services } = vueParser.parseForESLint(source, { ...options, parser: espree });
  const document = services.getDocumentFragment();
  return {
    tokens: ast.tokens,
    comments: [...ast.comments, ...document.comments, ...styleComments(source, document.children)],
  };
}

function fingerprint(source, path) {
  const { tokens, comments } = parseSource(source, path);
  const syntax = tokens.map(({ type, range: [start, end] }) => [type, source.slice(start, end)]);
  const segments = [];
  let cursor = 0;
  for (const { type, range: [start, end] } of comments.sort((a, b) => a.range[0] - b.range[0])) {
    segments.push(source.slice(cursor, start));
    // Preserve comment kind, line terminators (which affect ASI), and comment boundaries.
    segments.push([type, source.slice(start, end).replace(/[^\r\n\u2028\u2029]/g, '')]);
    cursor = end;
  }
  segments.push(source.slice(cursor));
  // This also compares every non-comment character in the template and style blocks.
  return JSON.stringify([syntax, segments]);
}

function main() {
  const paths = git('diff', '--name-only', '--no-renames', '-z', 'HEAD', '--', 'tools/', 'overlay/')
    .split('\0')
    .filter((path) => /\.(?:js|mjs|cjs|vue)$/.test(path) && !excluded.test(path) && path !== checker);
  let differences = 0;
  for (const path of paths) {
    const before = git('show', `HEAD:${path}`);
    const after = readFileSync(resolve(root, path), 'utf8').replace(/\r\n/g, '\n');
    if (fingerprint(before.replace(/\r\n/g, '\n'), path) !== fingerprint(after, path)) {
      console.error(`Tokens or non-comment source differ: ${path}`);
      differences++;
    }
  }
  console.log(`${paths.length} JS/Vue files checked, ${differences} token differences`);
  process.exitCode = Number(differences > 0);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main();
