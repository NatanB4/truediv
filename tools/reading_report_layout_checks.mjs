import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { promisify } from "node:util";

const entry = "virtual:reading-report-test";
const fixture = `
import { createApp, h, nextTick } from 'vue';
import ReadingReport from '/src/components/ReadingReport.vue';
import NoticesButton from '/src/dashboard/NoticesButton.vue';
import '/src/style.css';
import '/src/ds12.css';
import '/src/profit-effects.css';
import '/src/components/overlay-v12.css';

const items = Array.from({ length: 60 }, (_, i) => (i + 1) + '× Superior Example Inventory Item').join(', ');
let previewFetches = 0;
let confirmations = 0;
window.truediv = {
  readingReportPreview: async () => ({ fields: { items: ++previewFetches > 3 ? 'Updated preview' : items } }),
  readingReportConfirm: async () => { confirmations++; return 'stale'; },
};
let now = 0;
performance.now = () => now;
const record = 'rr-' + 'a'.repeat(32) + '-' + 'b'.repeat(32);
const overlay = innerWidth === 325;
createApp({ render: () => h('div', { class: overlay ? 'ov ds12' : 'dash ds12', style: overlay ? { fontSize: '13px' } : {} },
  [h(NoticesButton), h(ReadingReport, { records: [record], overlay })]) }).mount('#app');
const trigger = document.querySelector('#app li button');
trigger.click();
setTimeout(async () => {
  const dialog = document.querySelector('dialog');
  const footer = dialog.querySelector('footer');
  frameElement.dataset.titleSize = getComputedStyle(dialog.querySelector('h2')).fontSize;
  frameElement.dataset.footerBorder = getComputedStyle(footer).borderTopColor;
  const warning = dialog.querySelector('p');
  const content = dialog.querySelector('dl').parentElement;
  const scroll = [content, ...ancestors(content, dialog)].find((el) => el.scrollHeight > el.clientHeight && getComputedStyle(el).overflowY === 'auto');
  const actions = [...footer.querySelectorAll('button')];
  const visible = (element) => {
    const rect = element.getBoundingClientRect();
    return rect.width > 0 && rect.top >= 0 && rect.bottom <= innerHeight;
  };
  const before = footer.getBoundingClientRect().top;
  const shown = actions.length === 2 && actions.every(visible) && visible(warning);
  if (scroll) scroll.scrollTop = scroll.scrollHeight;
  frameElement.dataset.footer = Boolean(shown && scroll?.scrollTop > 0 && before === footer.getBoundingClientRect().top && visible(warning));
  frameElement.dataset.buttonHeight = trigger.getBoundingClientRect().height;
  frameElement.dataset.description = document.getElementById(dialog.getAttribute('aria-describedby')) === warning;
  document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
  await nextTick();
  frameElement.dataset.escape = !dialog.open;
  if (dialog.open) return;
  trigger.click();
  now += 500;
  for (const type of ['mousedown', 'mouseup', 'click']) dialog.dispatchEvent(new MouseEvent(type, { bubbles: true }));
  frameElement.dataset.backdrop = !dialog.open;
  trigger.click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  actions[1].click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  frameElement.dataset.refreshed = [confirmations, previewFetches, dialog.open, dialog.textContent.includes('Updated preview')].join(',');
}, 25);

function* ancestors(element, boundary) {
  for (let parent = element.parentElement; parent && parent !== boundary; parent = parent.parentElement) yield parent;
}
`;

test("reading report closes with Esc and keeps actions visible while 60 items scroll", async (t) => {
  const overlay = new URL("../overlay/", import.meta.url);
  const require = createRequire(new URL("package.json", overlay));
  const { build } = await import(pathToFileURL(require.resolve("vite")).href);
  const { output } = await build({
    root: fileURLToPath(overlay),
    configLoader: "runner",
    logLevel: "error",
    plugins: [
      {
        name: entry,
        resolveId: (id) => (id === entry ? "\0" + id : null),
        load: (id) => (id === "\0" + entry ? fixture : null),
      },
    ],
    build: {
      write: false,
      rollupOptions: { input: entry, output: { format: "iife" } },
    },
  });
  const css = output
    .filter(({ fileName }) => fileName.endsWith(".css"))
    .map(({ source }) => source)
    .join("\n");
  const script = output.find(({ isEntry }) => isEntry).code;
  const document = `<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'"><style>${css}</style><div id="app"></div><script>${script}</script>`;
  const frames = [
    [325, 460],
    [1100, 750],
  ].map(
    ([width, height]) =>
      `<iframe width="${width}" height="${height}" srcdoc="${document.replaceAll("&", "&amp;").replaceAll('"', "&quot;")}"></iframe>`,
  );
  const profile = await mkdtemp(join(tmpdir(), "truediv-report-layout-"));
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
      "--force-device-scale-factor=1",
      "--window-size=1320,820",
      "--virtual-time-budget=3000",
      `--user-data-dir=${profile}`,
      "--dump-dom",
      pathToFileURL(html).href,
    ],
    { windowsHide: true, timeout: 20_000, maxBuffer: 4 * 1024 * 1024 },
  );
  await t.test("Esc closes above the mounted notices button", () => {
    assert.deepEqual(
      [...stdout.matchAll(/data-escape="([^"]+)"/g)].map((match) => match[1]),
      ["true", "true"],
    );
  });
  await t.test("the warning and footer remain visible at both heights", () => {
    assert.deepEqual(
      [...stdout.matchAll(/data-footer="([^"]+)"/g)].map((match) => match[1]),
      ["true", "true"],
    );
  });
  await t.test("app styles preserve the title size and footer border", () => {
    assert.deepEqual(
      [...stdout.matchAll(/data-title-size="([^"]+)"/g)].map(
        (match) => match[1],
      ),
      ["15px", "15px"],
    );
    assert.deepEqual(
      [...stdout.matchAll(/data-footer-border="([^"]+)"/g)].map(
        (match) => match[1],
      ),
      ["rgba(255, 255, 255, 0.1)", "rgba(255, 255, 255, 0.1)"],
    );
  });
  await t.test(
    "a stale confirmation refreshes the open dialog and waits for another click",
    () => {
      assert.deepEqual(
        [...stdout.matchAll(/data-refreshed="([^"]+)"/g)].map(
          (match) => match[1],
        ),
        ["1,4,true,true", "1,4,true,true"],
      );
    },
  );
  await t.test(
    "the trigger meets the target size, the warning describes the dialog, and the backdrop closes it",
    () => {
      for (const result of ["description", "backdrop"])
        assert.equal(
          stdout.split(`data-${result}="true"`).length - 1,
          2,
          result,
        );
      assert.deepEqual(
        [...stdout.matchAll(/data-button-height="([^"]+)"/g)].map(
          (match) => Number(match[1]) >= 24,
        ),
        [true, true],
      );
    },
  );
});
