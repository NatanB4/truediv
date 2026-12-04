// What pages and other programs are prevented from doing: overlay/electron/page-lockdown.cjs, the index.html CSP, package fuses,
// and the Chromium debugger. Imported by engine_runtime_test.mjs (does not run on its own).
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { test } from "node:test";

const require = createRequire(import.meta.url);
const { dataFolders, ignoreRemoteDebugging } = require("../overlay/electron/engine-runtime.cjs");
const { allowedUrl, lockDown } = require("../overlay/electron/page-lockdown.cjs");

const overlayFile = (name) => fs.readFileSync(new URL(`../overlay/${name}`, import.meta.url), "utf-8");
const APP_ROOT = "file:///C:/TrueDiv/resources/app.asar/dist/";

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

test("nada abre no navegador: nenhum arquivo do processo principal usa o shell do Electron", () => {
  const folder = new URL("../overlay/electron/", import.meta.url);
  for (const name of fs.readdirSync(folder)) {
    const text = fs.readFileSync(new URL(name, folder), "utf-8").replace(/\/\/.*$/gm, "");
    assert.doesNotMatch(text, /openExternal|openPath|showItemInFolder|\bshell\b|<webview|executeJavaScript|insertCSS/, name);
  }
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
