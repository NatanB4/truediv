// Renders real .vue components without a browser to test what each one wires up (tools/rate_components.mjs).
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const overlay = fileURLToPath(new URL('../overlay/', import.meta.url));
const require = createRequire(path.join(overlay, 'package.json'));
const load = (name) => import(pathToFileURL(require.resolve(name)).href);
const ENTRY = '\0render-entry';

const exportsFor = (components) => Object.entries(components).map(([name, file]) => `export { default as ${name} } from '@src/${file}';`);

async function bundle(entry, ssr, plugins = []) {
  const { build } = await load('vite');
  const { default: vue } = await load('@vitejs/plugin-vue');
  const { output } = await build({
    configFile: false,
    root: overlay,
    logLevel: 'error',
    plugins: [...plugins, vue(), { name: 'render-entry', resolveId: (id) => (id === ENTRY ? id : null), load: (id) => (id === ENTRY ? entry.join('\n') : null) }],
    resolve: { alias: [{ find: '@src', replacement: path.join(overlay, 'src') }] },
    ssr: { noExternal: true },
    build: { ssr, write: false, minify: false, rollupOptions: { input: ENTRY, preserveEntrySignatures: 'strict' } },
  });
  const code = output.find((chunk) => chunk.type === 'chunk' && chunk.isEntry).code;
  return import(`data:text/javascript;base64,${Buffer.from(code).toString('base64')}`);
}

export function clientRenderer(components, exports = []) {
  return bundle(["export { createRenderer, h, nextTick, ref } from 'vue';", ...exportsFor(components), ...exports], false);
}

// `components`: { Name: 'folder/Name.vue' } relative to overlay/src. Returns `draw(name, props)` => { html, text }.
export async function renderer(components, plugins) {
  const media = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  const storage = { getItem: () => null, setItem() {} };
  Object.assign(globalThis, { localStorage: storage, sessionStorage: storage, matchMedia: media });
  globalThis.window ??= {
    matchMedia: media,
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent() {},
    truediv: {},
    innerWidth: 1600,
    innerHeight: 900,
  };
  const page = await bundle(
    ["export { createSSRApp, h } from 'vue';", "export { renderToString } from 'vue/server-renderer';", "export { setLanguage } from '@src/i18n/index.js';", ...exportsFor(components)],
    true,
    plugins,
  );
  return async (name, props, language = 'pt-BR') => {
    window.truediv = { ...window.truediv, systemLocale: language };
    page.setLanguage(language);
    const app = page.createSSRApp({ render: () => page.h(page[name], props) });
    app.config.warnHandler = () => {};
    const html = await page.renderToString(app);
    const text = html
      .replace(/<!--.*?-->/gs, '')
      .replace(/<svg.*?<\/svg>/gs, '')
      .replace(/<[^>]+>/g, ' ')
      .replace(/&#39;/g, "'")
      .replace(/\s+/g, ' ');
    return { html, text: text.trim() };
  };
}
