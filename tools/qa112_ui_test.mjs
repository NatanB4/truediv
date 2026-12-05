import assert from 'node:assert/strict';
import { before, test } from 'node:test';
import { execFile } from 'node:child_process';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { promisify } from 'node:util';
import { component, mount, settle, text, vue } from './click_dom.mjs';
import { renderer } from './render_kit.mjs';
import appPackage from '../overlay/package.json' with { type: 'json' };
import { setLanguage } from '../overlay/src/i18n/index.js';
import './reading_report_layout_checks.mjs';

let draw;
before(async () => {
  setLanguage('pt-BR');
  draw = await renderer({
    PriceStatus: 'dashboard/PriceStatus.vue',
    StatsView: 'dashboard/StatsView.vue',
    NoiseVerdict: 'dashboard/NoiseVerdict.vue',
    SettingsSidebar: 'dashboard/settings/SettingsSidebar.vue',
    TimeSplit: 'dashboard/TimeSplit.vue',
    StrategyCompare: 'dashboard/StrategyCompare.vue',
  });
});

test('the time split translates the legend and accessible summary', async () => {
  const time = { total: 60, runs: 1, runs_measured: 1, seconds: { map: 10, hideout: 30, loading: 20 } };
  for (const [language, hideout, loading] of [
    ['pt-BR', 'Refúgio', 'Carregamento'],
    ['ja', '隠れ家', 'ロード'],
    ['en', 'Hideout', 'Loading'],
  ]) {
    const result = await draw('TimeSplit', { time }, language);
    assert.ok(result.text.includes(hideout) && result.text.includes(loading), result.text);
    const ariaLabel = result.html.match(/role="img" aria-label="([^"]*)"/)?.[1];
    assert.ok(ariaLabel?.includes(hideout) && ariaLabel.includes(loading), ariaLabel);
  }
});

test('the Brazilian Portuguese time legend translates Loading', async () => {
  const { text } = await draw('TimeSplit', { time: { total: 20, runs: 1, runs_measured: 1, seconds: { loading: 20 } } });
  assert.match(text, /Carregamento/);
  assert.doesNotMatch(text, /Loading/);
});

test('legacy statistics show the translated no-strategy label in text and title', async () => {
  const rows = [{ profile_id: null, profile_name: 'Sem estratégia', runs: 1 }];
  for (const [language, label] of [['en', 'No strategy'], ['ja', '戦略なし']]) {
    const result = await draw('StrategyCompare', { strategies: rows }, language);
    assert.ok(result.text.includes(label), result.text);
    assert.ok(result.html.includes(`title="${label}"`));
  }
});

for (const [language, fallback] of [
  ['en', 'No strategy'],
  ['ja', '戦略なし'],
]) {
  for (const engineName of ['Sem estratégia', null]) {
    test(`the ${language} comparison banner translates profile ID null with ${JSON.stringify(engineName)}`, async () => {
      const row = {
        runs: 5,
        p50: 2,
        p50_low: 1,
        p50_high: 3,
        div_per_hour_real: 2,
      };
      const strategies = [
        { ...row, profile_id: null, profile_name: engineName },
        { ...row, profile_id: 7, profile_name: 'Farm' },
      ];
      const noise = {
        status: 'real',
        first: 7,
        second: null,
        first_name: null,
        second_name: engineName,
      };
      const { html } = await draw('NoiseVerdict', { strategies, noise }, language);
      const banner = html.match(/role="status">.*?<\/p>/s)?.[0];
      assert.ok(banner?.includes(`Farm × ${fallback}`), banner);
    });
  }
}

test('statistics text remains readable at 1280 px in all three languages', async (t) => {
  const period = {
    by_map: [{ area: 'Pit', runs: 5, p25: 1, p50: 2, p75: 3 }],
    overall: { runs: 5, p25: -0.5, p50: 1, p75: 2.62, left_out: 3 },
  };
  const examples = [
    ['pt-BR', 'metade dos mapas entre −0,50 e +2,62 · 3 mapas com lucro incompleto (?) fora da conta'],
    ['en', 'half the maps between −0.50 and +2.62 · 3 maps with incomplete profit (?) excluded'],
    ['ja', 'マップの半数の範囲： −0.50 〜 +2.62 · 3 件のマップは利益が不完全（?）なため対象外です'],
  ];
  const dashboards = [];
  for (const [locale] of examples) {
    const { html } = await draw('StatsView', { period }, locale);
    dashboards.push(`<section lang="${locale}" class="dash" style="width:1280px;height:780px">${html}</section>`);
  }
  const overlay = new URL('../overlay/', import.meta.url);
  const require = createRequire(new URL('package.json', overlay));
  const { build } = await import(pathToFileURL(require.resolve('vite')).href);
  const { output } = await build({
    root: fileURLToPath(overlay),
    configLoader: 'runner',
    logLevel: 'error',
    build: { write: false },
  });
  const css = output
    .filter(({ fileName }) => fileName.endsWith('.css'))
    .map(({ source }) => source)
    .join('\n');
  assert.ok(css);
  const profile = await mkdtemp(join(tmpdir(), 'truediv-layout-'));
  t.after(() =>
    rm(profile, {
      recursive: true,
      force: true,
      maxRetries: 10,
      retryDelay: 100,
    }),
  );
  const fixture = join(profile, 'stats.html');
  await writeFile(
    fixture,
    `<!doctype html><html lang="ja"><meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-layout'">
    <style>${css}</style><body>${dashboards.join('')}
    <script nonce="layout">
      const heading = [...document.querySelectorAll('[lang="ja"] span')].find((span) => span.textContent === '大当たりなし');
      const range = document.createRange();
      range.selectNodeContents(heading);
      const lines = new Set([...range.getClientRects()].map((rect) => rect.top)).size;
      document.body.dataset.layout = [heading.closest('.dash').getBoundingClientRect().width, lines].join('x');
      for (const [locale, expected] of ${JSON.stringify(examples)}) {
        const dashboard = document.querySelector('section[lang="' + locale + '"]');
        const row = [...dashboard.querySelectorAll('article div')].find((node) => node.textContent.replace(/\\s+/g, ' ').trim() === expected);
        let visible = false;
        if (row) {
          range.selectNodeContents(row);
          const card = row.closest('article').getBoundingClientRect();
          const bounds = range.getBoundingClientRect();
          visible = row.scrollWidth <= row.clientWidth && bounds.right <= card.right && bounds.bottom <= card.bottom;
        }
        dashboard.dataset.summary = [visible, row?.title === expected].join(',');
      }
    </script></body></html>`,
  );
  const browser =
    process.env.TRUEDIV_TEST_CHROMIUM ??
    (process.platform === 'win32' ? join(process.env['ProgramFiles(x86)'] || 'C:/Program Files (x86)', 'Microsoft/Edge/Application/msedge.exe') : 'chromium');
  // This isolated process only renders the test fixture, which blocks external and local subresources.
  const { stdout } = await promisify(execFile)(
    browser,
    [
      '--headless=new',
      '--disable-gpu',
      '--in-process-gpu',
      '--no-sandbox',
      '--disable-background-networking',
      '--host-resolver-rules=MAP * ~NOTFOUND',
      '--no-first-run',
      '--no-default-browser-check',
      '--force-device-scale-factor=1',
      '--window-size=1320,820',
      `--user-data-dir=${profile}`,
      '--dump-dom',
      pathToFileURL(fixture).href,
    ],
    { windowsHide: true, timeout: 15_000 },
  );
  assert.equal(stdout.match(/<body[^>]*\bdata-layout="([^"]+)"/)?.[1], '1280x1');
  assert.deepEqual([...stdout.matchAll(/data-summary="([^"]+)"/g)].map((match) => match[1]), examples.map(() => 'true,true'));
});

async function strategyEditor(t, language = 'pt-BR') {
  setLanguage(language);
  t.after(() => setLanguage('pt-BR'));
  const CostProfiles = await component('dashboard/CostProfiles.vue');
  const state = vue.reactive({ saveReply: null });
  const sent = [];
  globalThis.document = { activeElement: null };
  globalThis.Document = class {};
  globalThis.ShadowRoot = class {};
  const previousWindow = globalThis.window;
  globalThis.window = { addEventListener() {}, removeEventListener() {} };
  const dom = mount(() =>
    vue.h(CostProfiles, {
      saveReply: state.saveReply,
      onSave: (value) => sent.push(structuredClone(value)),
    }),
  );
  t.after(() => {
    dom.unmount();
    delete globalThis.document;
    delete globalThis.Document;
    delete globalThis.ShadowRoot;
    globalThis.window = previousWindow;
  });
  await dom.click(dom.button({ 'pt-BR': 'Nova estratégia', en: 'New strategy', ja: '新しい戦略' }[language])[0]);
  const form = () => dom.find(({ tag }) => tag === 'form');
  const field = (label) => dom.find(({ tag, kids }) => tag === 'label' && kids.some((child) => child.tag === 'span' && text(child) === label));
  const input = (label) => field(label).kids.find(({ tag }) => tag === 'input');
  const name = dom.find(({ tag, props }) => tag === 'input' && props.maxlength === '60');
  name.props['onUpdate:modelValue']('Estrategia preco apagado');
  await settle();
  async function submit() {
    form().props.onSubmit({ preventDefault() {} });
    await settle();
  }
  return { dom, state, sent, form, field, input, submit };
}

test('after losing a confirmation a retry uses the same creation identity and a fresh reply identity', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const { state, sent, form, input, submit } = await strategyEditor(t);
  input('Preço').props['onUpdate:modelValue'](2);
  await submit();
  t.mock.timers.tick(10_000);
  await settle();
  await submit();
  const [first, retry] = sent;
  assert.ok(first.profile_creation_id, 'a creation needs a stable key before the first send');
  assert.equal(retry.profile_creation_id, first.profile_creation_id);
  assert.notEqual(retry.profile_request_id, first.profile_request_id);
  state.saveReply = {
    type: 'notice',
    profile_request_id: first.profile_request_id,
    code: 'engine.cost.profile_saved',
  };
  await settle();
  assert.ok(form());
  state.saveReply = {
    ...state.saveReply,
    profile_request_id: retry.profile_request_id,
  };
  await settle();
  assert.equal(form(), undefined);
});

for (const [language, waystone, tablet, placeholder] of [
  ['pt-BR', 'Pedra-guia', 'Tábua', 'Pedra-guia T15…'],
  ['ja', 'ウェイストーン', '石板', 'ウェイストーン T15…'],
]) {
  test(`the ${language} strategy editor defaults to the localized waystone and tablet labels`, async (t) => {
    const { dom } = await strategyEditor(t, language);
    const kind = dom.find(({ tag }) => tag === 'select');
    const label = () => dom.find(({ tag, props }) => tag === 'input' && props.placeholder === placeholder);
    assert.equal(label().value, waystone);
    kind.props.onChange({ target: { value: 'tablet' } });
    await settle();
    assert.equal(label().value, tablet);
  });
}

test('a rejected strategy save preserves the draft until the engine confirms a retry', async (t) => {
  const { state, sent, form, field, input, submit } = await strategyEditor(t);
  const price = () => input('Preço');
  price().props['onUpdate:modelValue'](2);
  await submit();
  assert.ok(form(), 'the form stays open while saving');
  await submit();
  assert.equal(sent.length, 1);
  state.saveReply = { type: 'error', cmd: 'profile_save', profile_request_id: sent[0].profile_request_id, component_index: 0, code: 'engine.cost.price_limit', params: { limit: 1, unit: 'div' } };
  await settle();
  assert.match(text(field('Preço')), /1.*div/);
  await submit();
  assert.deepEqual(sent[1].profile, sent[0].profile, 'the name and components survive refusal');
  state.saveReply = { type: 'notice', profile_request_id: sent[0].profile_request_id, code: 'engine.cost.profile_saved' };
  await settle();
  assert.ok(form(), 'a late response cannot close the new attempt');
  state.saveReply = { ...state.saveReply, profile_request_id: sent[1].profile_request_id };
  await settle();
  assert.equal(form(), undefined);
});

test('an empty draft price prevents saving and shows an error beside the field', async (t) => {
  const { sent, field, input, submit } = await strategyEditor(t);
  assert.equal(input('Preço').value, '');
  await submit();
  assert.equal(sent.length, 0);
  assert.match(text(field('Preço')), /Informe um preço/);
  assert.equal(input('Preço').props['aria-invalid'], true);
});

test('typing zero explicitly sends a free strategy component', async (t) => {
  const { sent, field, input, submit } = await strategyEditor(t);
  input('Preço').props['onUpdate:modelValue'](0);
  await submit();
  assert.equal(sent.length, 1);
  assert.equal(sent[0].profile.components[0].price, 0);
  assert.equal(field('Preço').kids.some(({ props }) => props.role === 'alert'), false);
});

test('the editor refuses invalid cost fields', async (t) => {
  const { sent, field, input, submit } = await strategyEditor(t);
  for (const [value, message] of [
    [-1, /zero ou um valor positivo/],
    [NaN, /informe um número/],
    [Infinity, /informe um número/],
    [100_000_000, /menor que/],
    [100_000_001, /menor que/],
  ]) {
    input('Preço').props['onUpdate:modelValue'](value);
    await submit();
    assert.equal(sent.length, 0);
    assert.match(text(field('Preço')), message);
  }
  input('Preço').props['onUpdate:modelValue'](2);
  input('Qtd').props['onUpdate:modelValue'](0);
  await submit();
  assert.equal(sent.length, 0);
  assert.match(text(field('Qtd')), /1/);
});

test('Settings shows the app version', async () => {
  const result = await draw('SettingsSidebar', { activeId: 'sessions', titleId: 'settings' });
  assert.ok(result.text.includes(`v${appPackage.version}`), result.text);
});

test('the disabled price refresh explains why in all languages', async () => {
  for (const [language, reason] of [
    ['pt-BR', 'A atualização de preços está desligada.'],
    ['en', 'Price updates are turned off.'],
    ['ja', '価格の更新は無効です。'],
  ]) {
    const result = await draw('PriceStatus', { prices: { enabled: false } }, language);
    assert.match(result.html, /<button\b[^>]*disabled/);
    assert.ok(result.text.includes(reason), result.text);
  }
});

test('cached quotes remain visible with refresh off and no promise to download now', async () => {
  const cached = { ninja_at: '2026-12-04T12:00:00Z', ninja_cached: true };
  const off = await draw('PriceStatus', {
    prices: { ...cached, enabled: false },
  });
  assert.match(off.text, /poe\.ninja/);
  assert.match(off.text, /A atualização de preços está desligada/);
  assert.doesNotMatch(off.text, /Baixa as duas cotações agora/);
  const on = await draw('PriceStatus', {
    prices: { ...cached, enabled: true },
  });
  assert.match(on.text, /Baixa as duas cotações agora/);
});

test('renaming strips control characters and keeps empty edits open with feedback', async (t) => {
  const SessionsPanel = await component('dashboard/SessionsPanel.vue');
  const sent = [];
  globalThis.document = { activeElement: null };
  globalThis.Document = class {};
  globalThis.ShadowRoot = class {};
  t.after(() => {
    delete globalThis.document;
    delete globalThis.Document;
    delete globalThis.ShadowRoot;
  });
  const dom = mount(() => vue.h(SessionsPanel, {
    sessions: [{ id: 1, name: 'Farm' }],
    active: 1,
    onSession: (...args) => sent.push(args),
  }));
  t.after(dom.unmount);
  const rename = () => dom.button('Renomear')[0];
  const form = () => dom.find(({ tag }) => tag === 'form');
  async function submit(value) {
    const input = dom.find(({ tag, props }) => tag === 'input' && props.maxlength === '60');
    input.props['onUpdate:modelValue'](value);
    await settle();
    form().props.onSubmit({ preventDefault() {} });
    await settle();
  }
  await dom.click(rename());
  await submit('a\0\u0085b');
  assert.deepEqual(sent, [['session_rename', { id: 1, name: 'ab' }]]);
  await dom.click(rename());
  for (const value of ['', '   ', '\0']) {
    await submit(value);
    assert.match(text(dom.find(({ tag }) => tag === 'li')), /O nome da sessão não pode ficar vazio/);
    assert.ok(form());
    assert.equal(sent.length, 1);
  }
});
