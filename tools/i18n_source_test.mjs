import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import catalog from '../overlay/src/i18n/pt-BR.js';
import en from '../overlay/src/i18n/en.js';
import ja from '../overlay/src/i18n/ja.js';

const require = createRequire(new URL('../overlay/package.json', import.meta.url));
const { parse, parseExpression } = require('@babel/parser');
const { parse: parseSfc } = require('@vue/compiler-sfc');
const { parse: parseTemplate, NodeTypes } = require('@vue/compiler-dom');
const scope = new URL('../overlay/', import.meta.url);

// O simulador do mascote é uma entrada de desenvolvimento fora do app distribuído.
const excluded = /^src\/(?:assets\/|i18n\/|mascot-preview\/)/;
const invariant = new Set([
  'TrueDiv',
  'Breu',
  'Path of Exile 2',
  'PoE 2',
  'poe.ninja',
  'Client.txt',
  'KakaoClient.txt',
  'Steam',
  'logs',
  'Hideout',
  'Divine Orb',
  'Exalted Orb',
  'Chaos Orb',
  'Sandspit · T15',
  'Delirium',
  'CSV',
  'Zip',
  'div',
  'Div/h',
  'div/h',
  '/h',
  'ex',
  'px',
  'ms',
  's',
  'KB',
  'MB',
  '0 KB',
  'Ctrl+C',
  'Ctrl+V',
  'Esc',
  'OK',
  'v1.2',
  'Português (Brasil)',
  'English',
  '日本語',
  'Waystone',
  'Tablet',
  'Jackpot',
  'poe.ninja ·',
]);
const named = new Map([
  [
    'electron/client-log.cjs',
    new Set([
      'Program Files (x86)',
      'Program Files',
      'SteamLibrary',
      'Grinding Gear Games',
      'Games',
      'common',
      'steamapps',
      'System32',
      'SteamPath',
      'InstallPath',
      'InstallLocation',
      'folder',
      'game',
    ]),
  ], // Caminhos procurados no Windows.
  ['src/effects.js', new Set(['neutral', 'green', 'gold', 'red', 'loss'])], // Aparência e estado das animações.
  ['src/mascot-gestures.js', new Set(['wake', 'single'])], // Estados do jogador de gestos do Breu.
  ['src/mascot-visibility.js', new Set(['hidden'])], // Estado de visibilidade do Breu.
  ['src/quotes.js', new Set(['unpriced'])], // Identificador interno de uma cotação parcial.
  ['src/dashboard/settings/OverlayPreview.vue', new Set(['transition', 'transform'])], // Propriedades CSS.
  ['src/dashboard/settings/corners.js', new Set(['top left', 'top right', 'bottom left', 'bottom right'])], // transform-origin.
  ['src/dashboard/mapDropsOutside.js', new Set(['d'])], // Seleção da preposição na função local.
  ['src/dashboard/UnknownCells.vue', new Set(['select, input'])], // Seletor de controles.
  [
    'electron/engine-commands.cjs',
    new Set(['comando desconhecido', '{value} de janela sem permissão ({value})', '{value} com valor que não vira JSON', '{value} grande demais']),
  ], // Motivos internos.
  ['electron/engine-runtime.cjs', new Set(['{value}… (cortada: {value} caracteres)', ', com Infinity ou NaN'])], // Diagnóstico.
  ['electron/client-log-setup.cjs', new Set(['player'])], // Origem do caminho configurado.
  ['electron/engine-supervisor.cjs', new Set(['start', 'crash'])], // Classificação de falha.
  ['electron/ipc-guard.cjs', new Set(['overlay'])], // Identidade da janela emissora.
  ['electron/settings-store.cjs', new Set(['{value}.corrupt-{value}'])], // Nome da cópia preservada.
  ['src/itemLabels.js', new Set(['Únicos', 'Tábuas', 'Outros', 'Outros monetários', 'Uniques', 'Tablets', 'Other'])], // IDs de categoria e aliases antigos.
  ['src/costs.js', new Set(['Tablets', 'Waystones'])], // IDs de categoria recebidos do motor.
  ['src/dashboard/categories.js', new Set(['Other'])], // ID da categoria residual na barra de loot.
]);
// Atributos com valores governados pelo HTML, ARIA, CSS ou pelo protocolo do componente.
const machineAttributes =
  /^(?:aria-(?!label$|description$|valuetext$|roledescription$|placeholder$)|class$|style$|id$|for$|role$|type$|ref$|data-|viewBox$|preserveAspectRatio$|xmlns$|href$|src$|tabindex$|inputmode$|variant$|pose$|mark-size$|spellcheck$|autocomplete$|pattern$|name$|size$|width$|height$|step$|min$|max$|vector-effect$|shape-rendering$|stroke-linecap$|stroke-linejoin$|key$|value$|mode$|color$|fill$|stroke$|d$|lang$|to$|scope$|target$|rel$|dir$|orientation$|virtual$|transform$|transition$)/;
const machineFields =
  /^(?:id|key|cmd|code|kind|type|status|event|errorCode|corner|action|tone|class|className|color|swatch|style|origin|pos|previewPos|gifPos|path|channel|effect|sound|icon|state|location|tag|value|sectionId|group|order|mode|side|reason|currency)$/;
const proseFields =
  /^(?:alt|label|text|message|description|title|placeholder|emptyText|subtitle|detail|help|tooltip|prompt|warning|sentence|keywords|hint|body|caption|short|desc|long|name)$/;
const machineCalls =
  /^(?:\$emit|toggle|playCue|play|logEngine|refused|Error|getAttribute|readFile|writeFile|localeCompare|hasOwn|t|translate|require|Symbol|resolve|joinpath|defineModel|defineEmits|readFileSync|writeFileSync|readFile|writeFile|once|on|off|emit|send|sendSync|invoke|handle|removeAllListeners|addEventListener|removeEventListener|setAttribute|dispatchEvent|appendSwitch|getSwitchValue|getPath|setPath|inject|provide|getElementById|querySelector|querySelectorAll|closest|matches|includes|startsWith|endsWith|indexOf|replace|replaceAll|split|classList|playUiSound|command|normalize|trim|has|is|sort|clear|removeItem|getItem|setItem|openSync|toString|toLowerCase|setWindowOpenHandler|add|set|log|warn|error|debug|info|exec|toLocaleLowerCase)$/;
const structured =
  /^(?:[.#/\\]|--|(?:https?|data|file|node|app):)|^(?:rgba?|var|calc|drop-shadow|linear-gradient|cubic-bezier|scale|translate[XY]?)\(|^\S+\/\S+$|^[A-Z0-9_]{2,}$|^[\w./-]+\.(?:js|cjs|html|json|png|webp|jpg|woff2|wav|ogg|exe|ico|txt|npz|csv)$|^\{value\}(?:[.:/?+%\s×−–-]*\{value\})*[.:%×/?!–−-]*$/;
const css = /^(?:!?[a-z0-9_:#./()[\]%>,=&-]+(?:\s+|$)){2,}$/i;
const callName = (node) => node?.callee?.name ?? node?.callee?.property?.name;
const machineToken = /^(?:[a-zA-Z][a-zA-Z0-9]*|[a-zA-Z0-9]+[-_.:][a-zA-Z0-9_.:-]+)$/;
const cssToken = /^[!\w:%#./()[\],>&=-]+$/;
const isCall = (node) => node?.type === 'CallExpression' || node?.type === 'OptionalCallExpression' || node?.type === 'NewExpression';
const literal = (node) =>
  node.type === 'TemplateLiteral'
    ? node.quasis.map(({ value }) => value.cooked ?? value.raw).join('{value}')
    : node.type === 'StringLiteral'
      ? node.value
      : null;

function walk(node, parents, visit) {
  if (!node?.type) return;
  visit(node, parents);
  for (const [key, value] of Object.entries(node)) {
    if (['loc', 'comments', 'extra', 'leadingComments', 'trailingComments', 'innerComments'].includes(key)) continue;
    if (Array.isArray(value)) for (const child of value) walk(child, [node, ...parents], visit);
    else walk(value, [node, ...parents], visit);
  }
}

function material(source, file) {
  const scripts = [];
  const templateLiterals = [];
  function js(text, offset, target = null) {
    if (!text.trim()) return;
    let ast;
    if (target !== null) {
      try {
        ast = parseExpression(text);
      } catch {
        ast = parse(text, { allowReturnOutsideFunction: true, errorRecovery: true });
      }
    } else ast = parse(text, { sourceType: 'unambiguous' });
    scripts.push({ ast, offset, target });
  }
  if (!file.endsWith('.vue')) js(source, 0);
  else {
    const { descriptor } = parseSfc(source, { filename: file });
    for (const script of [descriptor.script, descriptor.scriptSetup]) if (script) js(script.content, script.loc.start.offset);
    if (descriptor.template) {
      const offset = descriptor.template.loc.start.offset;
      const tree = parseTemplate(descriptor.template.content, { whitespace: 'preserve' });
      function visit(node) {
        if (node.type === NodeTypes.TEXT) templateLiterals.push({ text: node.content, at: offset + node.loc.start.offset });
        if (node.type === NodeTypes.INTERPOLATION) js(node.content.content, offset + node.content.loc.start.offset, 'interpolation');
        for (const prop of node.props ?? []) {
          const name = prop.arg?.content ?? prop.name;
          if (prop.type === NodeTypes.ATTRIBUTE && prop.value)
            templateLiterals.push({ text: prop.value.content, at: offset + prop.loc.start.offset, attribute: name });
          if (prop.type === NodeTypes.DIRECTIVE && prop.exp && !['for', 'slot'].includes(prop.name)) {
            js(prop.exp.content, offset + prop.exp.loc.start.offset, prop.name === 'bind' ? name : prop.name === 'on' ? 'event' : prop.name);
          }
        }
        for (const child of node.children ?? []) visit(child);
      }
      visit(tree);
    }
  }
  return { scripts, templateLiterals };
}

const numericFormatters = new Set(['number', 'fixed', 'percent', 'div', 'signed', 'rateText', 'signedRate', 'duration', 'durationWords']);

function formattedStyles(source, file) {
  const { scripts } = material(source, file);
  const formatted = new Set();
  const derived = new Map();
  const styleBindings = scripts.filter(({ target }) => target === 'style');
  if (!styleBindings.length) return [];

  const usesFormat = (ast) => {
    let found = false;
    walk(ast, [], (node, [parent]) => {
      if (node.type === 'Identifier' && formatted.has(node.name) && (node !== parent?.key || parent.computed)) found = true;
      if (node.type === 'MemberExpression' && ['NumberFormat', 'toLocaleString'].includes(node.property.name)) found = true;
    });
    return found;
  };
  for (const { ast, target } of scripts) {
    if (target !== null) continue;
    walk(ast, [], (node) => {
      if (node.type === 'ImportDeclaration' && node.source.value.endsWith('/format.js')) {
        for (const specifier of node.specifiers) if (numericFormatters.has(specifier.imported?.name)) formatted.add(specifier.local.name);
      }
      if (node.type === 'VariableDeclarator' && node.id.type === 'Identifier' && node.init) derived.set(node.id.name, node.init);
    });
  }
  let size;
  do {
    size = formatted.size;
    for (const [name, expr] of derived) if (!formatted.has(name) && usesFormat(expr)) formatted.add(name);
  } while (size !== formatted.size);
  return styleBindings.filter(({ ast }) => usesFormat(ast)).map(({ offset }) => source.slice(0, offset).split('\n').length);
}

test('a localized number in a Vue style binding is rejected, including through a helper', () => {
  const examples = (width) => `
    <script setup>
    import { percent as displayPercent } from '../format.js';
    const pct = (share) => displayPercent(share, 1);
    const style = { width: ${width} };
    </script>
    <template><div :style="style">{{ pct(group.share) }}</div></template>
  `;
  assert.equal(formattedStyles(examples('pct(group.share)'), 'LootPanel.vue').length, 1);
  assert.equal(formattedStyles(examples('(group.share * 100).toFixed(1) + "%"'), 'LootPanel.vue').length, 0);
  assert.equal(formattedStyles('<template><div :style="{ left: value.toLocaleString() }" /></template>', 'Layout.vue').length, 1);
});

test('overlay style bindings use locale-independent geometry', () => {
  const overlay = new URL('src/', scope);
  const violations = readdirSync(overlay, { recursive: true })
    .filter((file) => file.endsWith('.vue'))
    .flatMap((file) => formattedStyles(readFileSync(new URL(file.replaceAll('\\', '/'), overlay), 'utf8'), file).map((line) => `${file}:${line}`));
  assert.deepEqual(violations, []);
});

function technical(node, parents, target) {
  const [parent, outer] = parents;
  const field = parent?.type === 'ObjectProperty' ? (parent.key.name ?? parent.key.value) : null;
  if (/^(?:Import|Export|Directive|BinaryExpression|SwitchCase|RegExp|TaggedTemplateExpression)/.test(parent?.type ?? '')) return true;
  if (['MemberExpression', 'OptionalMemberExpression'].includes(parent?.type) && parent.property === node) return true;
  if (parent?.type === 'ObjectProperty' && parent.key === node) return true;
  if (field && machineFields.test(field) && machineToken.test(literal(node))) return true;
  if (
    parent?.type === 'CallExpression' &&
    callName(parent) === 'join' &&
    /^(?:path|win32|posix)$/.test(parent.callee.object?.name ?? parent.callee.object?.property?.name ?? '')
  )
    return true;
  if (isCall(parent) && machineCalls.test(callName(parent) ?? '')) return true;
  if (isCall(parent) && callName(parent) === 'join') return !/\p{L}/u.test(literal(node));
  if (parent?.type === 'ObjectProperty' && field === 'default' && outer?.type === 'ObjectExpression') return false;
  if (target && machineAttributes.test(target)) return true;
  if (
    parents.some(
      (ancestor, i) =>
        isCall(ancestor) &&
        (['log', 'warn', 'debug', 'Error', 'logEngine', 'refused'].includes(callName(ancestor)) ||
          (callName(ancestor) === 't' && ancestor.arguments[0] === (i ? parents[i - 1] : node))),
    )
  )
    return true;
  if (target && ['if', 'else-if', 'show', 'model'].includes(target)) return true;
  if (parents.some((ancestor) => ancestor.type === 'ObjectProperty' && /^(?:class|style|props|params)$/.test(ancestor.key.name ?? ''))) return true;
  return false;
}

const keyboard = new Set(['I', 'Alt', 'Shift', 'Control', 'Meta', 'Dead', 'Process', 'Unidentified', 'Home', 'End']);
const presentationTokens = new Set([
  'assertive',
  'polite',
  'false',
  'true',
  '0.6em',
  'v1.2',
  'auto',
  'smooth',
  'manual',
  'line',
  'chip',
  'banner',
  'compact',
  'idle',
  'happy',
]);

function findUiLiterals(source, file, knownTokens = new Set()) {
  const { scripts, templateLiterals } = material(source, file);
  const failures = [];
  function report(text, at, attribute) {
    const message = text.trim().replace(/\s+/g, ' ');
    if (attribute && machineAttributes.test(attribute)) return;
    if (keyboard.has(message)) return;
    if (!/\p{L}/u.test(message.replaceAll('{value}', '')) || invariant.has(message) || named.get(file)?.has(message)) return;
    failures.push({ message, line: source.slice(0, at).split('\n').length });
  }
  for (const { text, at, attribute } of templateLiterals) report(text, at, attribute);
  const enumTokens = new Set(knownTokens);
  for (const { ast, target } of scripts)
    walk(ast, [], (node, parents) => {
      const value = literal(node);
      if (value && /^[\w-]+$/.test(value) && technical(node, parents, target)) enumTokens.add(value);
    });
  for (const { ast, offset, target } of scripts)
    walk(ast, [], (node, parents) => {
      const value = literal(node);
      if (value === null || technical(node, parents, target)) return;
      const message = value.trim();
      const [parent] = parents;
      const isProseField =
        (parent?.type === 'ObjectProperty' && proseFields.test(parent.key.name ?? '')) ||
        (parent?.type === 'VariableDeclarator' && /^(?:message|label|title|help|copy|phrase|subtitle|tooltip)$/.test(parent.id.name ?? ''));
      if (
        Object.hasOwn(catalog, message) ||
        /^truediv(?:\.[\w.-]+)?$/.test(message) ||
        structured.test(message) ||
        (!isProseField && css.test(message) && /[[-]/.test(message))
      )
        return;
      // Notação de máquinas e unidades do produto, sem inferir o idioma do texto.
      if (
        /^(?:[A-Za-z]:\\|HK(?:LM|CU)\\|\?url$)|^(?:[a-z]{2}-[A-Z]{2}|[a-zA-Z]+[A-Z][a-zA-Z]+|\d+(?:[.,]\d+)?\s?(?:em|rem|px|min\.?|h|s|div\/h)|v\d+\.\d+)$/.test(
          message,
        )
      )
        return;
      if (
        /^(?:\{value\})?[-#][A-Za-z]+[-\w.{}]*$|^[\w-]+-\{value\}$|^\{value\}(?:\{value\})* ?(?:px|KB|MB|div(?:\/h)?|Div)$|^1 div = \{value\} ex$|^\{value\} div \(\{value\}\)$/.test(
          message,
        )
      )
        return;
      if (/^(?:text|bg|ring|border|font|grid|flex|w|h|gap|p|m|px|py)-[\w#[\]./%-]+(?: \{value\})?$/.test(message)) return;
      if (/^(?:[a-z][\w-]*:)?\{value\}(?::\{value\})*(?:\.[\w.-]+)?$|^[\w-]+-\{value\}\.[a-z]+$|^(?:p25|p50|p75|seconds)$/.test(message)) return;
      if (/^max\(.*\)$/.test(message)) return;
      if (!isProseField && ((cssToken.test(message) && /[-:/[\]]/.test(message)) || presentationTokens.has(message))) return;
      if (/^\w+\[(?:type|data-[a-z-]+)=["'][^"']+["']\]$|^\[data-[a-z-]+=["'][^"']+["']\]$/.test(message)) return;
      if (
        !isProseField &&
        /^[a-z0-9_.:-]+$/.test(message) &&
        (enumTokens.has(message) ||
          /[_.:-]/.test(message) ||
          ['VariableDeclarator', 'AssignmentExpression', 'ArrayExpression', 'ObjectProperty', 'LogicalExpression'].includes(parent?.type))
      )
        return;
      report(value, offset + node.start);
    });
  return failures;
}

test('the static guard catches each reported interpolation, fragment and component attribute', () => {
  const snippets = [
    ['capture.js', "const unsure = amount ? \x60 · \x24{plural(amount, 'incerto', 'incertos')}\x60 : '';", 'incerto'],
    ['SessionReceipt.vue', "<script setup>const qualifier = () => done ? 'delas' : t('x');</script>", 'delas'],
    ['costs.js', 'const use = (line) => \x60uso \x24{line.use} de \x24{line.uses}\x60;', 'uso {value} de {value}'],
    ['stock.js', 'const other = (names) => \x60\x24{names[0]} e mais \x24{names.length - 1}\x60;', '{value} e mais {value}'],
    ['MapDrops.vue', '<script setup>const coverage = () => \x60 (\x24{a} de \x24{b} unidades)\x60;</script>', '({value} de {value} unidades)'],
    ['MapLog.vue', '<template><span>{{ truncated ? \x60\x24{a} de \x24{b}\x60 : total }}</span></template>', '{value} de {value}'],
    ['StatsView.vue', '<script setup>const strategy = () => \x60com \x24{name}\x60;</script>', 'com {value}'],
    ['UnknownCells.vue', '<template><span>{{ \x60Item: \x24{name}\x60 }}</span></template>', 'Item: {value}'],
    [
      'UniqueChooser.vue',
      '<template><ItemPicker empty-text="Nenhum único com esse nome no catálogo." /></template>',
      'Nenhum único com esse nome no catálogo.',
    ],
    ['LeagueDialog.vue', "<template><span>{{ earlier === 1 ? 'feito' : 'feitos' }}</span></template>", 'feito'],
    ['TimeSplit.vue', "<template><span>{{ deaths === 1 ? 'morte' : t('common.count.deaths') }}</span></template>", 'morte'],
    ['StartupCheck.vue', '<script setup>const summary = () => \x60\x24{waiting} aguardando\x60;</script>', '{value} aguardando'],
    ['UnknownCells.vue', '<script setup>const label = () => \x60entrada \x24{cell.entry}\x60;</script>', 'entrada {value}'],
    ['coverage.js', "const list = (parts) => parts.join(' e ');", 'e'],
    ['message.js', "const message = 'delas';", 'delas'],
    ['Event.vue', '<template><button @click="showToast(\'Salvo\')" /></template>', 'Salvo'],
    ['MascotSettings.vue', '<template><button>Mostrar</button></template>', 'Mostrar'],
    ['MascotSection.vue', '<template><Widget another-visible-prop=" arbitrary copy " /></template>', 'arbitrary copy'],
    ['mascot-texts.js', "const lines = ['Belo achado. Valeu ficar acordado.'];", 'Belo achado. Valeu ficar acordado.'],
    ['mascot-guide.js', "const lines = { hello: ['Você pode pular quando quiser.'] };", 'Você pode pular quando quiser.'],
  ];
  for (const [file, source, expected] of snippets) {
    assert.ok(
      findUiLiterals(source, file).some(({ message }) => message === expected),
      file + ': ' + expected,
    );
  }
});

const params = (message) => [...new Set(message.match(/\{\w+\}/g) ?? [])].sort();
const signatures = (messages) =>
  Object.fromEntries(
    Object.entries(messages).map(([key, value]) => {
      const forms = typeof value === 'string' ? [value] : Object.values(value);
      for (const form of forms) assert.deepEqual(params(form), params(forms[0]), key);
      return [key, params(forms[0])];
    }),
  );

test('the catalogs have the same keys and parameters, every key is used, and interface copy lives in the catalogs', () => {
  const expected = signatures(catalog);
  assert.deepEqual(signatures(en), expected);
  assert.deepEqual(signatures(ja), expected);
  const findings = [];
  const entries = [];
  const knownTokens = new Set();
  const usedKeys = new Set();
  for (const dir of ['src', 'electron']) {
    for (const entry of readdirSync(new URL(dir + '/', scope), { recursive: true })) {
      const file = dir + '/' + entry.replaceAll('\\', '/');
      if (!/\.(?:vue|js|cjs)$/.test(file) || excluded.test(file)) continue;
      const source = readFileSync(new URL(file, scope), 'utf8');
      entries.push([file, source]);
      for (const { ast, target } of material(source, file).scripts)
        walk(ast, [], (node, parents) => {
          const token = literal(node);
          if (token && machineToken.test(token) && technical(node, parents, target)) knownTokens.add(token);
          if (token && Object.hasOwn(catalog, token)) usedKeys.add(token);
          const [parent] = parents;
          if (token && isCall(parent) && callName(parent) === 't' && parent.arguments[0] === node && !Object.hasOwn(catalog, token)) {
            findings.push(file + ' is missing ' + token);
          }
        });
    }
  }
  for (const [file, source] of entries) {
    findings.push(...findUiLiterals(source, file, knownTokens).map(({ line, message }) => file + ':' + line + ' ' + JSON.stringify(message)));
  }
  // O motor envia essas chaves pelo protocolo. A paridade com o catálogo exportado fica em i18n_engine_test.mjs.
  for (const key of Object.keys(catalog)) if (!usedKeys.has(key) && !key.startsWith('engine.')) findings.push('Unused catalog key ' + key);
  assert.equal(findings.length, 0, findings.join('\n'));
});
