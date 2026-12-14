// What pages and other programs are prevented from doing: overlay/electron/page-lockdown.cjs, the index.html CSP, package fuses,
// and the Chromium debugger. Imported by engine_runtime_test.mjs (does not run on its own).
import assert from "node:assert/strict";
import childProcess from "node:child_process";
import fs from "node:fs";
import fsPromises from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { test } from "node:test";
const require = createRequire(import.meta.url);
const { dataFolders, ignoreRemoteDebugging } = require("../overlay/electron/engine-runtime.cjs");
const { allowedUrl, lockDown } = require("../overlay/electron/page-lockdown.cjs");

const overlayFile = (name) => fs.readFileSync(new URL(`../overlay/${name}`, import.meta.url), "utf-8");
const APP_ROOT = "file:///C:/TrueDiv/resources/app.asar/dist/";

test("only the packaged app removes the default menu before opening windows and disables DevTools", async () => {
  const { bootMain } = await import("./electron_main_kit.mjs");
  for (const packaged of [true, false]) {
    const main = await bootMain({ packaged });
    assert.equal(main.windows.length, 2);
    assert.deepEqual(main.windows.map((window) => window.options.webPreferences.devTools), [!packaged, !packaged]);
    const menu = main.calls.findIndex(([who, method, value]) => who === "Menu" && method === "setApplicationMenu" && value === null);
    const firstWindow = main.calls.findIndex(([, method]) => method === "create");
    if (packaged) assert.ok(menu >= 0 && menu < firstWindow);
    else assert.deepEqual(main.called("Menu", "setApplicationMenu"), []);
  }
});

test("only the unpackaged app allows requests for DevTools pages", async () => {
  const { bootMain } = await import("./electron_main_kit.mjs");
  for (const packaged of [true, false]) {
    const main = await bootMain({ packaged });
    assert.equal(main.requestCancelled("devtools://devtools/bundled/inspector.html"), packaged);
  }
});

test("acesso da página: só arquivo de disco local; a rede, inclusive o compartilhamento do Windows, é recusada", () => {
  const allowed = (url, platform = "win32") => allowedUrl(url, APP_ROOT, platform);
  for (const url of [`${APP_ROOT}index.html#dashboard`, "file:///Z:/fixtures/a/data/cache/icons/x.png", "file:///d:/x.png", "data:image/png;base64,AA=="]) {
    assert.equal(allowed(url), true, url);
  }
  for (const url of [
    "file://servidor/pasta/x.png",
    "file://servidor/C:/x.png",
    "file:////servidor/pasta/x.png",
    "file://///servidor/pasta/x.png",
    "file:///\\\\servidor\\pasta\\x.png",
    "file:///./pipe/x",
    "file:///?/UNC/servidor/x",
    "file:///%5C%5Cservidor/x.png",
    "http://127.0.0.1/x.png",
    "https://example.com/",
    "ws://127.0.0.1:80/",
    "ftp://example.com/x",
    "blob:file:///1234",
    "javascript:alert(1)",
    "about:blank",
    "chrome-extension://x/y.js",
    "",
    undefined,
  ]) {
    assert.equal(allowed(url), false, String(url));
  }
  assert.equal(allowed("file:///fixtures/a/x.png", "linux"), true);
  assert.equal(allowed("file:////servidor/x.png", "linux"), false);
  // App run from a network folder: only its own folder.
  const share = "file://servidor/TrueDiv/resources/app.asar/dist/";
  assert.equal(allowedUrl(`${share}index.html`, share, "win32"), true);
  assert.equal(allowedUrl("file://servidor/outra/x.png", share, "win32"), false);
});

function locked(folders) {
  const handlers = {};
  const refused = [];
  const listen = (target) => Object.assign(target, { on: (name, fn) => (handlers[name] = fn) });
  const session = listen({ webRequest: { onBeforeRequest: (fn) => (handlers.request = fn) } });
  for (const name of ["setPermissionRequestHandler", "setPermissionCheckHandler", "setDevicePermissionHandler"]) session[name] = (fn) => (handlers[name] = fn);
  const app = listen({});
  lockDown({ app, session: { defaultSession: session }, page: path.resolve("dist/index.html"), folders, refused: (text) => refused.push(text) });
  const contents = listen({ setWindowOpenHandler: (fn) => (handlers.open = fn) });
  handlers["web-contents-created"]({}, contents);
  return { handlers, refused };
}

test("permissões: todas negadas, no pedido e na consulta, e o que foi recusado fica no log", () => {
  const { handlers, refused } = locked();
  for (const permission of ["media", "display-capture", "geolocation", "notifications", "clipboard-read", "openExternal", "fullscreen", "nova-que-ainda-nao-existe"]) {
    handlers.setPermissionRequestHandler({}, permission, (granted) => assert.equal(granted, false, permission));
    assert.equal(handlers.setPermissionCheckHandler({}, permission), false, permission);
  }
  assert.equal(handlers.setDevicePermissionHandler({}), false);
  assert.equal(refused.length, 8);
});

test("toda página que o app criar: sem janela nova, sem sair do app, sem webview, sem download e sem rede", () => {
  const { handlers } = locked();
  assert.deepEqual(handlers.open({ url: "https://example.com" }), { action: "deny" });
  for (const name of ["will-navigate", "will-frame-navigate", "will-redirect", "will-attach-webview", "will-download"]) {
    let prevented = false;
    handlers[name]({ preventDefault: () => (prevented = true) });
    assert.equal(prevented, true, name);
  }
  const request = (url) => {
    let answer;
    handlers.request({ url, resourceType: "image" }, (value) => (answer = value));
    return answer.cancel;
  };
  assert.equal(request("https://example.com/x.png"), true);
  assert.equal(request("file://servidor/x.png"), true);
  assert.equal(request("data:image/png;base64,AA=="), false);
});

test("only the guarded external-link path can open a URL in the default browser", () => {
  const folder = new URL("../overlay/electron/", import.meta.url);
  for (const name of fs.readdirSync(folder)) {
    const text = fs.readFileSync(new URL(name, folder), "utf-8").replace(/\/\/.*$/gm, "");
    assert.doesNotMatch(text, /openPath|<webview|executeJavaScript|insertCSS/, name);
    if (name !== "reading-report.cjs") assert.doesNotMatch(text, /openExternal|showItemInFolder/, name);
    if (!["main.cjs", "reading-report.cjs"].includes(name)) assert.doesNotMatch(text, /\bshell\b/, name);
  }
  assert.equal(allowedUrl("https://github.com/NatanB4/truediv/issues/new?template=leitura-errada.yml", APP_ROOT, "win32"), false);
});

const ISSUE = "https://github.com/NatanB4/truediv/issues/new?template=leitura-errada.yml";
const RECORD = "rr-" + "a".repeat(32) + "-" + "b".repeat(32);

function reports() {
  assert.ok(fs.existsSync(new URL("../overlay/electron/reading-report.cjs", import.meta.url)));
  return require("../overlay/electron/reading-report.cjs");
}

test("o aviso da prévia informa o envio ao abrir o formulário nos três idiomas", () => {
  const { translate } = require("../overlay/src/i18n/core.js");
  const checks = {
    en: /fields.+GitHub.+before.+submit/i,
    "pt-BR": /campos.+GitHub.+antes.+enviar/i,
    ja: /項目.+送信前.+GitHub/,
  };
  for (const [locale, warning] of Object.entries(checks)) {
    assert.match(translate(locale, "readingReport.publicWarning"), warning, locale);
  }
});

test("o endereço da issue tem campos codificados; só a lista é truncada e outros endereços são recusados", async () => {
  const { issueSummary, openReadingIssue } = reports();
  const reading = {
    version: "1.2.3", language: "ja", resolution: [1920, 1080], map: { area: "Ice Cave & Co", seed: "9223372036854775807" },
    items: Array.from({ length: 60 }, (_, i) => ({ name: "Example's Orb ".repeat(8) + i, quantity: 5 })),
    confidence: { level: "unknown", flags: ["tooltip_partial"] },
  };
  const summary = issueSummary(reading);
  assert.ok(summary.url.startsWith(ISSUE + "&"));
  assert.ok(summary.url.length <= 2081);
  const params = new URL(summary.url).searchParams;
  assert.equal(params.get("map"), "Ice Cave & Co (9223372036854775807)");
  assert.equal(params.get("version"), "1.2.3");
  assert.equal(params.get("language"), "ja");
  assert.equal(params.get("resolution"), "1920 × 1080");
  assert.equal(params.get("flags"), "Lucro incompleto, Células cobertas por uma dica");
  assert.match(params.get("items"), /…$/u);
  assert.equal(params.get("items"), summary.fields.items);
  assert.match(params.get("attachment"), /grid\.png/);
  const opened = [];
  const shell = { openExternal: async (url) => opened.push(url) };
  for (const url of ["https://example.com", summary.url.replace("github.com", "github.com.evil.example"),
    summary.url.replace("/issues/new?", "/issues/new/other?"), summary.url.replace("leitura-errada.yml", "bug.yml"),
    summary.url.replace("https:", "http:"), summary.url + "#fragment", summary.url + "&template=bug.yml"]) {
    assert.equal(await openReadingIssue(shell, url), false, url);
  }
  assert.deepEqual(opened, []);
  assert.equal(await openReadingIssue(shell, summary.url), true);
  assert.deepEqual(opened, [summary.url]);
});

test("reading confidence is localized in the preview and the GitHub form", (t) => {
  const { setLanguage, getLanguage } = require("../overlay/electron/i18n.cjs");
  const { issueSummary } = reports();
  const original = getLanguage();
  t.after(() => setLanguage(original));
  for (const [locale, expected] of [
    ["en", "Incomplete profit, Missing inventory baseline"],
    ["pt-BR", "Lucro incompleto, Leitura de base ausente"],
    ["ja", "不完全な利益, 基準の読み取りなし"],
  ]) {
    setLanguage(locale);
    const summary = issueSummary({ confidence: { level: "unknown", flags: ["no_base", "no_base", "internal_code"] } });
    assert.equal(summary.fields.flags, expected);
    assert.equal(new URL(summary.url).searchParams.get("flags"), expected);
  }
});

test("o Electron aceita 2081 caracteres codificados no Windows e recusa 2082", async () => {
  const { openReadingIssue } = reports();
  const prefix = ISSUE + "&version=1&language=en&resolution=1920x1080&map=Map&flags=firm&attachment=grid.png&items=";
  const url = prefix + "a".repeat(2081 - prefix.length);
  const opened = [];
  const shell = { openExternal: async (value) => opened.push(value) };
  assert.equal(await openReadingIssue(shell, url), true);
  assert.equal(await openReadingIssue(shell, url + "a"), false);
  assert.deepEqual(opened, [url]);
});

test("um registro adulterado com campos fixos grandes demais não produz uma URL para envio", () => {
  const { issueSummary } = reports();
  assert.equal(issueSummary({
    version: "界".repeat(128),
    map: { area: "界".repeat(100) },
    confidence: { flags: Array(24).fill("z".repeat(32)) },
  }), null);
});

test("prévia não cria relatório nem abre browser; confirmação usa os mesmos bytes e só aceita o ID da prévia", async (t) => {
  const { createReadingReports } = reports();
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "truediv-reading-"));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const folder = path.join(home, "data", "reading-records", RECORD);
  const output = path.join(home, "data", "reports", RECORD);
  fs.mkdirSync(folder, { recursive: true });
  const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a20QAAAAASUVORK5CYII=", "base64");
  const json = JSON.stringify({ version: "1.2.3", language: "en", map: { area: "Ice Cave", seed: 17 }, items: [] });
  fs.writeFileSync(path.join(folder, "grid.png"), png);
  fs.writeFileSync(path.join(folder, "reading.json"), json);
  const calls = [];
  const shell = {
    showItemInFolder: (file) => calls.push(["reveal", file]),
    openExternal: async (url) => calls.push(["browser", url]),
  };
  const service = createReadingReports({ root: home, app: { isPackaged: false }, shell });
  const player = {};
  assert.equal(await service.confirm(player, RECORD), false);
  assert.equal(await service.preview(player, "../" + RECORD), null);
  const preview = await service.preview(player, RECORD);
  assert.equal(preview.image, "data:image/png;base64," + png.toString("base64"));
  assert.equal(preview.fields.map, "Ice Cave (17)");
  assert.equal(fs.existsSync(output), false);
  assert.deepEqual(calls, []);
  assert.equal(await service.confirm({}, RECORD), false);
  assert.equal(await service.confirm(player, ISSUE), false);
  fs.writeFileSync(path.join(folder, "reading.json"), "{}");
  assert.equal(await service.confirm(player, RECORD), true);
  assert.deepEqual(fs.readFileSync(path.join(output, "grid.png")), png);
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(output, "reading.json"), "utf8")), { ...JSON.parse(json), storage: "report" });
  const [action, revealed] = calls[0];
  assert.equal(action, "reveal");
  assert.equal(fs.realpathSync.native(revealed), fs.realpathSync.native(path.join(output, "grid.png")));
  assert.ok(calls[1][1].startsWith(ISSUE + "&"));
  assert.equal(await service.confirm(player, RECORD), false);
});

test("overlapping reading confirmations share success and open GitHub once", async (t) => {
  const { createReadingReports } = reports();
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "truediv-reading-"));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const folder = path.join(home, "data", "reading-records", RECORD);
  fs.mkdirSync(folder, { recursive: true });
  fs.writeFileSync(path.join(folder, "grid.png"), Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]));
  fs.writeFileSync(path.join(folder, "reading.json"), "{}");
  const calls = [];
  const shell = { showItemInFolder: () => calls.push("reveal"), openExternal: async () => calls.push("browser") };
  const service = createReadingReports({ root: home, app: { isPackaged: false }, shell });
  const overlay = {}, dashboard = {};
  assert.ok(await service.preview(overlay, RECORD));
  assert.ok(await service.preview(dashboard, RECORD));
  assert.deepEqual(await Promise.all([service.confirm(overlay, RECORD), service.confirm(dashboard, RECORD)]), [true, true]);
  assert.deepEqual(calls, ["reveal", "browser"]);
  assert.equal(await service.confirm(overlay, RECORD), false);
  assert.equal(await service.confirm(dashboard, RECORD), false);
});

test("overlapping reading confirmations with different localized payloads require a new preview and confirmation", async (t) => {
  const { createReadingReports } = reports();
  const { setLanguage, getLanguage } = require("../overlay/electron/i18n.cjs");
  const original = getLanguage();
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "truediv-reading-"));
  t.after(() => {
    setLanguage(original);
    fs.rmSync(home, { recursive: true, force: true });
  });
  const folder = path.join(home, "data", "reading-records", RECORD);
  fs.mkdirSync(folder, { recursive: true });
  fs.writeFileSync(path.join(folder, "grid.png"), Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]));
  fs.writeFileSync(path.join(folder, "reading.json"), JSON.stringify({
    map: { area: "Ice Cave", seed: 12 },
    items: Array.from({ length: 60 }, () => ({ name: "Example's Orb ".repeat(8).trim(), quantity: 5 })),
    confidence: { level: "unknown", flags: ["no_base", "mostly_unpriced"] },
  }));
  const browsing = Promise.withResolvers();
  const hold = Promise.withResolvers();
  const urls = [];
  const shell = {
    showItemInFolder() {},
    async openExternal(url) {
      urls.push(url);
      browsing.resolve();
      await hold.promise;
    },
  };
  const service = createReadingReports({ root: home, app: { isPackaged: false }, shell });
  const overlay = {}, dashboard = {};
  setLanguage("en");
  const firstPreview = await service.preview(overlay, RECORD);
  const first = service.confirm(overlay, RECORD);
  await Promise.race([browsing.promise, first]);
  setLanguage("ja");
  const secondPreview = await service.preview(dashboard, RECORD);
  assert.notEqual(firstPreview.fields.items, secondPreview.fields.items);
  const second = service.confirm(dashboard, RECORD);
  hold.resolve();
  assert.equal(await first, true);
  assert.equal(await second, "stale");
  assert.deepEqual(urls.map((url) => new URL(url).searchParams.get("items")), [firstPreview.fields.items]);
  assert.equal(await service.confirm(dashboard, RECORD), false);
  assert.deepEqual(await service.preview(dashboard, RECORD), secondPreview);
  assert.equal(await service.confirm(dashboard, RECORD), true);
  assert.equal(new URL(urls.at(-1)).searchParams.get("items"), secondPreview.fields.items);
});

test("prévia e relatório recusam um FixtureData que resolve para um compartilhamento", async (t) => {
  const { createReadingReports } = reports();
  // The resolver canonicalizes ancestors before probing this folder, including Windows 8.3 temp paths.
  const home = fs.mkdtempSync(path.join(fs.realpathSync.native(os.tmpdir()), "truediv-local-review-"));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const parent = path.join(home, "data", "reading-records");
  const folder = path.join(parent, RECORD);
  fs.mkdirSync(folder, { recursive: true });
  fs.writeFileSync(path.join(folder, "grid.png"), Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]));
  fs.writeFileSync(path.join(folder, "reading.json"), "{}");
  const realpath = fsPromises.realpath;
  let redirectToShare = true;
  let redirects = 0;
  const probes = [];
  const lstat = fsPromises.lstat;
  t.mock.method(fsPromises, "lstat", async (value, ...args) => {
    if (/^\/+test-server\/share(?:\/|$)/.test(value.replaceAll("\\", "/"))) {
      probes.push(value);
      throw new Error("Unexpected access to the simulated share");
    }
    if (redirectToShare && value.startsWith(home + path.sep)) probes.push(value);
    return lstat(value, ...args);
  });
  t.mock.method(fsPromises, "realpath", async (value, ...args) => {
    if (redirectToShare && value === home) {
      redirects += 1;
      return "//test-server/share";
    }
    return realpath(value, ...args);
  });
  const calls = [];
  const shell = { showItemInFolder: () => calls.push("reveal"), openExternal: async () => calls.push("browser") };
  const service = createReadingReports({ root: home, app: { isPackaged: true, getPath: () => home }, shell });
  const player = {};
  const preview = await service.preview(player, RECORD);
  assert.equal(redirects, 1, "Preview must encounter the simulated share");
  assert.equal(preview, null);
  assert.deepEqual(probes, []);
  redirectToShare = false;
  assert.ok(await service.preview(player, RECORD));
  redirectToShare = true;
  const confirmed = await service.confirm(player, RECORD);
  assert.equal(redirects, 2, "Confirmation must encounter the simulated share");
  assert.equal(confirmed, false);
  assert.deepEqual(probes, []);
  assert.deepEqual(calls, []);
  assert.equal(fs.existsSync(path.join(home, "reports")), false);
});

test("prévia e confirmação recusam drives mapeados antes do primeiro acesso ao disco", { skip: process.platform !== "win32" }, async (t) => {
  const { createReadingReports } = reports();
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "truediv-mapped-review-"));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const folder = path.join(home, "data", "reading-records", RECORD);
  fs.mkdirSync(folder, { recursive: true });
  fs.writeFileSync(path.join(folder, "grid.png"), Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]));
  fs.writeFileSync(path.join(folder, "reading.json"), "{}");
  const probes = [];
  const lstat = fsPromises.lstat;
  t.mock.method(fsPromises, "lstat", async (value, ...args) => {
    if (/^Z:\\/i.test(value)) {
      probes.push(value);
      throw Object.assign(new Error("Synthetic unmapped probe"), { code: "ENOENT" });
    }
    return lstat(value, ...args);
  });
  const queries = [];
  t.mock.method(childProcess, "execFile", (_program, args, options, done) => {
    if (args.at(-1).includes("Z:\\")) queries.push(options.windowsHide);
    done(null, args.at(-1).includes("Z:\\") ? "4\n" : "3\n", "");
  });
  const calls = [];
  const shell = { showItemInFolder: () => calls.push("reveal"), openExternal: async () => calls.push("browser") };
  let userData = "Z:\\TrueDiv";
  const service = createReadingReports({ root: home, app: { isPackaged: true, getPath: () => userData }, shell });
  const player = {};
  assert.equal(await service.preview(player, RECORD), null);
  assert.deepEqual(probes, []);
  userData = home;
  assert.ok(await service.preview(player, RECORD));
  userData = "Z:\\TrueDiv";
  assert.equal(await service.confirm(player, RECORD), false);
  assert.deepEqual(probes, []);
  assert.deepEqual(calls, []);
  assert.deepEqual(queries, [true, true]);
});

test("CSP: nega tudo por padrão e só libera o que o app usa; sem base, formulário, objeto, iframe, worker nem rede", () => {
  const [, content] = overlayFile("index.html").match(/http-equiv="Content-Security-Policy"\s+content="([^"]+)"/);
  const csp = Object.fromEntries(content.split(";").map((part) => part.trim().split(/\s+/)).map(([name, ...values]) => [name, values.join(" ")]));
  for (const name of ["default-src", "base-uri", "form-action", "object-src", "frame-src", "worker-src", "connect-src", "manifest-src"]) {
    assert.equal(csp[name], "'none'", name);
  }
  assert.equal(csp["script-src"], "'self'", "nem inline nem eval");
  for (const [name, values] of Object.entries(csp)) assert.doesNotMatch(values, /\*|https?:|wss?:|unsafe-eval|blob:/, name);
});

test("fuses do pacote: Node, NODE_OPTIONS e --inspect desligados; integridade do ASAR ligada e só o ASAR carrega", () => {
  const { build, dependencies } = JSON.parse(overlayFile("package.json"));
  assert.deepEqual(build.electronFuses, {
    runAsNode: false,
    enableNodeOptionsEnvironmentVariable: false,
    enableNodeCliInspectArguments: false,
    enableEmbeddedAsarIntegrityValidation: true,
    onlyLoadAppFromAsar: true,
  });
  assert.equal(build.asar, true, "sem o ASAR, a integridade não vale nada");
  assert.ok(!build.asarUnpack);
  assert.ok(build.files.includes("!node_modules/**/*"), "nenhuma dependência de node no pacote");
  assert.ok(!Object.keys(dependencies).some((name) => name.includes("electron")));
});

test("depurador do Chromium: no app instalado só vale com a pasta de dados explícita (QA); no desenvolvimento, sempre", (t) => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "truediv-dbg-"));
  const real = path.join(home, "TrueDiv");
  fs.mkdirSync(real);
  const removed = ({ packaged, dataDir, appData = home }) => {
    const names = [];
    const commandLine = { hasSwitch: () => dataDir !== undefined, getSwitchValue: () => dataDir, removeSwitch: (name) => names.push(name) };
    ignoreRemoteDebugging({ isPackaged: packaged, getPath: () => appData, commandLine });
    return names;
  };
  const ALL = ["remote-debugging-port", "remote-debugging-pipe", "remote-debugging-address"];
  assert.deepEqual(removed({ packaged: true }), ALL);
  assert.deepEqual(removed({ packaged: true, dataDir: "" }), ALL, "vazio não é outra pasta");
  // The player's folder, however it is written, is not the QA folder.
  const ways = [real, `${real}${path.sep}`, path.join(home, "x", "..", "TrueDiv"), path.relative(process.cwd(), real)];
  if (process.platform === "win32") ways.push(real.toUpperCase(), real.replaceAll("\\", "/"));
  // Trailing dot and space, which Windows ignores, the device prefix, and the network share for the disk itself (only available
  // to administrators).
  const share = `\\\\localhost\\${real.replace(":", "$")}`;
  if (process.platform === "win32") {
    ways.push(`${real}.`, `${real} `, `${real}..\\`, `\\\\?\\${real}`, `\\\\.\\${real}`, ...(fs.existsSync(share) ? [share, `${share}.`] : []));
  }
  const link = path.join(home, "atalho");
  fs.symlinkSync(real, link, "junction");
  for (const dataDir of [...ways, link]) assert.deepEqual(removed({ packaged: true, dataDir }), ALL, dataDir);
  for (const dataDir of [path.join(home, "qa"), path.join(real, "..", "TrueDiv2")]) assert.deepEqual(removed({ packaged: true, dataDir }), [], dataDir);
  // First launch: the folder does not yet exist, and Windows is case-insensitive.
  const fresh = path.join(home, "perfil novo");
  assert.deepEqual(removed({ packaged: true, appData: fresh, dataDir: path.join(fresh, "TRUEDIV") }), ALL);
  assert.deepEqual(removed({ packaged: true, appData: fresh, dataDir: path.join(fresh, "TRUEDIV2") }), []);
  if (process.platform === "win32") {
    for (const dataDir of [path.join(fresh, "TrueDiv."), path.join(fresh, "truediv "), path.join(`${fresh}.`, "TrueDiv"), path.join(link, "..", "perfil novo", "TrueDiv")]) {
      assert.deepEqual(removed({ packaged: true, appData: fresh, dataDir }), ALL, dataDir);
    }
  }
  const letter = [..."QRUVWXYZ"].find((name) => process.platform === "win32" && !fs.existsSync(`${name}:\\`));
  if (letter) assert.deepEqual(removed({ packaged: true, appData: `${letter}:\\perfil`, dataDir: `${letter.toLowerCase()}:\\PERFIL\\truediv` }), ALL, "disco fora do ar");
  assert.deepEqual(removed({ packaged: false }), []);
  // Keep it disabled when the path cannot be checked.
  const denied = t.mock.method(fs, "statSync", () => {
    throw Object.assign(new Error("negado"), { code: "EPERM" });
  });
  assert.deepEqual(removed({ packaged: true, dataDir: path.join(home, "qa") }), ALL);
  denied.mock.restore();
  fs.rmSync(home, { recursive: true, force: true });
});

test("FixtureData redirecionado para a rede: só a pasta de dados do app é lida de lá, e as vizinhas continuam recusadas", { skip: process.platform !== "win32" }, () => {
  const data = "\\\\nas\\perfis\\a b\\FixtureData\\Roaming\\TrueDiv\\data";
  const allowed = (url, folders = [data]) => allowedUrl(url, APP_ROOT, "win32", folders);
  const base = "file://nas/perfis/a%20b/FixtureData/Roaming/TrueDiv/data";
  assert.equal(allowed(`${base}/cache/icons/x.png`), true);
  assert.equal(allowed(`${base.toUpperCase().replace("FILE", "file")}/CACHE/x.png`), true, "o Windows não distingue maiúscula");
  for (const url of [
    base,
    `${base}2/x.png`,
    `${base}/../window.json`,
    `${base}/%2e%2e/window.json`,
    `${base}/..%5c..%5cx.png`,
    "file://nas/perfis/a%20b/FixtureData/Roaming/x.png",
    "file://nas/perfis/outro/FixtureData/Roaming/TrueDiv/data/x.png",
    "file://outro/perfis/a%20b/FixtureData/Roaming/TrueDiv/data/x.png",
    "http://nas/perfis/a%20b/FixtureData/Roaming/TrueDiv/data/x.png",
  ]) {
    assert.equal(allowed(url), false, url);
  }
  assert.equal(allowed(`${base}/x.png`, []), false, "sem a pasta, nada da rede");
});

test("a pasta de dados na rede vale na página de verdade, e só ela", { skip: process.platform !== "win32" }, () => {
  const { handlers } = locked(["\\\\nas\\perfil\\TrueDiv\\data"]);
  const cancelled = (url) => {
    let answer;
    handlers.request({ url, resourceType: "image" }, (value) => (answer = value));
    return answer.cancel;
  };
  assert.equal(cancelled("file://nas/perfil/TrueDiv/data/cache/x.png"), false);
  assert.equal(cancelled("file://nas/perfil/x.png"), true);
});

test("pastas de dados: a do jogador no app instalado, a do repositório no desenvolvimento, e a forma real de cada uma", () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "truediv-dir-"));
  const link = path.join(home, "atalho");
  fs.mkdirSync(path.join(home, "real"));
  fs.symlinkSync(path.join(home, "real"), link, "junction");
  const real = fs.realpathSync.native(path.join(home, "real"));
  assert.deepEqual(dataFolders({ isPackaged: true, getPath: () => link }, "C:/repo"), [path.join(link, "data"), path.join(real, "data")]);
  assert.deepEqual(dataFolders({ isPackaged: false, getPath: () => link }, path.join(home, "nada")), [path.join(home, "nada", "data")]);
  fs.rmSync(home, { recursive: true, force: true });
});

test("the release action only opens the exact latest TrueDiv release URL", async () => {
  const { LATEST_RELEASE } = require("../overlay/electron/page-lockdown.cjs");
  const { openAllowedExternal } = reports();
  assert.equal(allowedUrl(LATEST_RELEASE, APP_ROOT, "win32"), false);
  assert.equal(LATEST_RELEASE, "https://github.com/NatanB4/truediv/releases/latest");
  const opened = [];
  const shell = { openExternal: async (url) => opened.push(url) };
  for (const url of [LATEST_RELEASE + "?x=1", LATEST_RELEASE + "/", LATEST_RELEASE + "#section", "https://example.com"]) {
    assert.equal(await openAllowedExternal(shell, url, "release"), false);
  }
  assert.equal(await openAllowedExternal(shell, LATEST_RELEASE, "release"), true);
  assert.deepEqual(opened, [LATEST_RELEASE]);
});
