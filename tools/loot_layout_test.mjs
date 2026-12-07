import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { promisify } from "node:util";

const entry = "\0loot-layout-test";
const cases = [853, 960, 1100, 1282, 1440].flatMap((width) =>
  ["pt-BR", "en", "ja"].map((locale) => ({ width, locale })),
);
const fixture = `
import { createApp, h, nextTick, ref } from 'vue';
import MapsView from '/src/dashboard/MapsView.vue';
import { setLanguage, t } from '/src/i18n/index.js';
import '/src/style.css';
import '/src/ds12.css';

setLanguage(frameElement.lang);
window.truediv = { command() {} };
const names = [
  'Divine Orb', 'Omen of Sinistral Exaltation', 'Perfect Exalted Orb',
  'A Very Long Example Item Name With More Text Than Two Lines Can Hold In The Loot Grid At Every Supported Width',
];
const items = Array.from({ length: 16 }, (_, index) => ({
  id: String(index), name: names[index % names.length], quantity: 1, unit: 1, total: 1, category: 'Currency',
  reason: index % 2 ? 'wide_range' : null,
}));
const history = {
  runs: ref([]), selected: ref('sample'), selectedRun: ref({ state: 'sealed', cost_divine: 0.5 }),
  totals: ref({}), cumulative: ref([]), confidence: ref(null), waiting: ref(false), loading: ref(false), historyTotal: ref(0),
};
createApp({
  render: () => h('main', { class: 'dash ds12 bg-ink text-slate-200 h-full flex flex-col px-4' }, [
    h(MapsView, { live: {}, history, lootItems: items, range: 'all', compact: innerWidth < 1100 }),
  ]),
}).mount('#app');

const loot = document.querySelector('[data-guide="loot"]');
const cards = [...loot.querySelectorAll('[data-item-row]')];
const scroll = cards[0].parentElement.parentElement.parentElement;
const column = loot.parentElement;
const costTitle = [...column.querySelectorAll('h2')].find((heading) => heading.textContent === t('dashboard.runCost.mapCost'));
const bounds = (element) => element.getBoundingClientRect();
const contains = (outer, inner) => inner.left >= outer.left - 1 && inner.top >= outer.top - 1 &&
  inner.right <= outer.right + 1 && inner.bottom <= outer.bottom + 1;
const paint = (element) => {
  const range = document.createRange();
  range.selectNodeContents(element);
  return [...range.getClientRects()];
};
const countLines = (element) => {
  const box = bounds(element);
  return new Set(paint(element).filter((line) => line.top < box.bottom - 3).map((line) => line.top)).size;
};
const overflowing = cards.flatMap((card, index) => {
  const action = card.parentElement.querySelector('[data-not-drop]');
  const box = bounds(card);
  const button = bounds(action);
  const aligned = Math.abs((button.top + button.bottom - box.top - box.bottom) / 2) < 1;
  return aligned && contains(box, button) && [...card.querySelectorAll('div,span,svg')].every((node) => contains(box, bounds(node))) &&
    card.scrollWidth <= card.clientWidth + 1 ? [] : [index];
});
const rows = new Map();
for (const card of cards) {
  const { top, bottom } = bounds(card);
  if (!rows.has(top)) rows.set(top, []);
  rows.get(top).push(bottom);
}
const namesInCards = cards.map((card, i) => [...card.querySelectorAll('span')].find((node) => node.textContent === items[i].name));
const namePadding = namesInCards.every((name, i) => bounds(name).top - bounds(cards[i]).top >= 6);
const shortName = countLines(namesInCards[0]) === 1;
const clampedName = countLines(namesInCards[3]) === 2 && paint(namesInCards[3]).at(-1).bottom > bounds(namesInCards[3]).bottom;
const initialGap = bounds(cards[0]).top - bounds(scroll).top;
const costPadding = bounds(costTitle.closest('section')).top - bounds(column).top;
const costVisible = contains(bounds(column), bounds(costTitle));
column.scrollTop = bounds(costTitle).top - bounds(column).top + 5;
const costTitleIsPartial = bounds(costTitle).top < bounds(column).top && bounds(costTitle).bottom > bounds(column).top;
column.scrollTop = 0;
scroll.scrollTop = initialGap + 14;
const firstRowIsPartial = bounds(cards[0]).top < bounds(scroll).top && bounds(cards[0]).bottom > bounds(scroll).top;
scroll.scrollTop = scroll.scrollHeight;
const finalGap = bounds(scroll).bottom - bounds(cards.at(-1)).bottom;
scroll.scrollTop = 0;

const action = cards[0].parentElement.querySelector('[data-not-drop]');
action.click();
await nextTick();
const confirmation = loot.querySelector('[data-not-drop-confirm]');
const confirmFits = [...confirmation.querySelectorAll('button')].every((button) => contains(bounds(confirmation), bounds(button)));
const focusConfirm = document.activeElement === confirmation.querySelector('button');
confirmation.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
await nextTick();
await nextTick();

frameElement.dataset.result = JSON.stringify({
  overflowing,
  paired: [...rows.values()].some((row) => row.length === 2),
  equalRows: [...rows.values()].every((row) => Math.max(...row) - Math.min(...row) < 1),
  namePadding,
  fullTooltips: namesInCards.every((name, i) => name.title === items[i].name),
  shortName, clampedName,
  uncertain: cards[1].textContent.includes(t('dashboard.maps.review.uncertainPrice')) &&
    !cards[0].textContent.includes(t('dashboard.maps.review.uncertainPrice')),
  initialGap, finalGap, firstRowIsPartial,
  lootFade: getComputedStyle(scroll).maskImage.includes('linear-gradient'),
  costPadding, costVisible, costTitleIsPartial, costFade: getComputedStyle(column).maskImage.includes('linear-gradient'),
  confirmFits, focusConfirm, focusRestored: document.activeElement === loot.querySelector('[data-not-drop="0"]'),
});
`;

test("loot stays aligned and controls fit at dashboard widths in all locales", async (t) => {
  const overlay = new URL("../overlay/", import.meta.url);
  const require = createRequire(new URL("package.json", overlay));
  const { build } = await import(pathToFileURL(require.resolve("vite")).href);
  const { output } = await build({
    root: fileURLToPath(overlay),
    configLoader: "runner",
    logLevel: "error",
    plugins: [
      {
        name: "loot-layout-test",
        resolveId: (id) => (id === entry ? id : null),
        load: (id) => (id === entry ? fixture : null),
      },
    ],
    build: { write: false, minify: false, rollupOptions: { input: entry } },
  });
  const css = output
    .filter(({ fileName }) => fileName.endsWith(".css"))
    .map(({ source }) => source)
    .join("\n");
  const script = output.find(({ isEntry }) => isEntry).code;
  const page = `<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'"><style>${css}</style><div id="app"></div><script type="module">${script}</script>`;
  const frames = cases.map(
    ({ width, locale }) =>
      `<iframe lang="${locale}" width="${width}" height="480" srcdoc="${page.replaceAll("&", "&amp;").replaceAll('"', "&quot;")}"></iframe>`,
  );
  const profile = await mkdtemp(join(tmpdir(), "truediv-loot-layout-"));
  t.after(() =>
    rm(profile, {
      recursive: true,
      force: true,
      maxRetries: 10,
      retryDelay: 100,
    }),
  );
  const html = join(profile, "layout.html");
  await writeFile(
    html,
    `<!doctype html><meta charset="utf-8"><style>iframe { position: absolute; inset: 0 auto auto 0; }</style>${frames.join("")}`,
  );
  const browser =
    process.env.TRUEDIV_TEST_CHROMIUM ??
    (process.platform === "win32"
      ? join(
          process.env["ProgramFiles(x86)"] || "C:/Program Files (x86)",
          "Microsoft/Edge/Application/msedge.exe",
        )
      : "chromium");
  const { stdout } = await promisify(execFile)(
    browser,
    [
      "--headless=new",
      "--disable-gpu",
      "--in-process-gpu",
      "--no-sandbox",
      "--disable-background-networking",
      "--host-resolver-rules=MAP * ~NOTFOUND",
      "--no-first-run",
      "--no-default-browser-check",
      "--window-size=1460,500",
      "--virtual-time-budget=4000",
      `--user-data-dir=${profile}`,
      "--dump-dom",
      pathToFileURL(html).href,
    ],
    { windowsHide: true, timeout: 25_000, maxBuffer: 32 * 1024 * 1024 },
  );
  const results = [...stdout.matchAll(/data-result="([^"]+)"/g)].map(
    ([, result]) => JSON.parse(result.replaceAll("&quot;", '"')),
  );
  assert.equal(
    results.length,
    cases.length,
    "every dashboard fixture must render",
  );
  for (const [index, { width, locale }] of cases.entries()) {
    await t.test(`${width}px ${locale}`, () => {
      const {
        overflowing,
        paired,
        initialGap,
        finalGap,
        costPadding,
        ...checks
      } = results[index];
      assert.deepEqual(
        overflowing,
        [],
        "each card contains its contents and the centered exclusion button",
      );
      assert.equal(
        paired,
        width >= 1100,
        "the grid changes column count with the available panel width",
      );
      assert.ok(
        initialGap >= 4 && finalGap >= 4,
        "both ends of the loot list have breathing room",
      );
      assert.ok(
        costPadding >= 4,
        "the map cost card has space from the scroll edge",
      );
      for (const [name, value] of Object.entries(checks))
        assert.equal(value, true, name);
    });
  }
});
