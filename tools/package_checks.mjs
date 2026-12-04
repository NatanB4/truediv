// Check the pre-installer package and app.asar. Also included by engine_runtime_test.mjs.
import assert from "node:assert/strict";
import fs from "node:fs";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";

const { LICENSES, asarProblems, knownNames, packageProblems, writeFilesList } = createRequire(import.meta.url)("../overlay/installer/check-package.cjs");

const overlay = (name) => fs.readFileSync(new URL(`../overlay/${name}`, import.meta.url), "utf-8").replace(/\r\n/g, "\n");
const { build } = JSON.parse(overlay("package.json"));
const ENGINE_LICENSES = Object.keys(JSON.parse(overlay("installer/engine-licenses.json")));

test("licenças: o build leva a GPL, o THIRD_PARTY.md, a licença da fonte e a dos ícones nos caminhos esperados", () => {
  assert.deepEqual(Object.keys(LICENSES), ["LICENSE", "LICENSE-EXCEPTION", "THIRD_PARTY.md", "src/assets/fonts/GEIST-OFL.txt", "src/assets/icons/pixel/LICENSE.txt", "ffmpeg/NOTICE.txt", "mobilenetv2/LICENSE", "mobilenetv2/NOTICE.txt", ...ENGINE_LICENSES.map((name) => `engine/${name}`)]);
  const copied = Object.fromEntries(build.extraResources.map(({ from, to }) => [from, to]));
  for (const [name, source] of Object.entries(LICENSES)) {
    if (name.startsWith("engine/")) {
      assert.equal(source, `../build/licenses/${name}`);
      continue;
    }
    assert.equal(copied[source], `licenses/${name}`);
    assert.ok(fs.statSync(new URL(`../overlay/${source}`, import.meta.url)).size > 500, name);
  }
  assert.equal(copied["../build/licenses/engine"], "licenses/engine");
  assert.match(overlay("src/assets/fonts/GEIST-OFL.txt"), /SIL OPEN FONT LICENSE Version 1\.1/);
  assert.match(overlay("src/assets/icons/pixel/LICENSE.txt"), /MIT License[\s\S]*Gerrit Halfmann/);
  // Every local license text referenced by THIRD_PARTY.md is included.
  const links = [...overlay("THIRD_PARTY.md").matchAll(/\]\(([^)]+\.txt)\)/g)].map(([, target]) => target);
  const notes = new URL("../overlay/THIRD_PARTY.md", import.meta.url);
  for (const target of links) {
    const file = new URL(target, notes);
    if (file.protocol !== "file:") continue;
    assert.ok(fs.statSync(file).isFile(), target);
    assert.equal(copied[target], `licenses/${target}`, target);
  }
  assert.equal(build.afterPack, "installer/check-package.cjs", "o build confere o pacote pronto");
});

const OVERLAY_ROOT = fileURLToPath(new URL("../overlay/", import.meta.url));
const BUILD_GLOBS = build.files.filter((entry) => typeof entry === "string");
const I18N_FILES = fs.readdirSync(path.join(OVERLAY_ROOT, "src/i18n"), { recursive: true, withFileTypes: true })
  .filter((entry) => entry.isFile())
  .map((entry) => path.relative(OVERLAY_ROOT, path.join(entry.parentPath, entry.name)).split(path.sep).join("/"))
  .filter((name) => BUILD_GLOBS.some((glob) => !glob.startsWith("!") && path.posix.matchesGlob(name, glob)))
  .filter((name) => !BUILD_GLOBS.some((glob) => glob.startsWith("!") && path.posix.matchesGlob(name, glob.slice(1))));
const ASAR_FILES = ["electron/main.cjs", "electron/preload.cjs", "electron/icon.png", "dist/index.html", "package.json", ...I18N_FILES];

test("app.asar accepts the real i18n files selected by the build globs", () => {
  assert.ok(I18N_FILES.includes("src/i18n/index.js"));
  const files = ASAR_FILES.map((name) => ({ name, entry: {} }));
  assert.deepEqual(asarProblems(files), []);
});

// A fake package: the same folders as win-unpacked, with an app.asar containing only the header.
function unpacked(t, { asar = [...ASAR_FILES, "dist/assets/a.js"], flags = {} } = {}) {
  const out = fs.mkdtempSync(path.join(os.tmpdir(), "truediv-pacote-"));
  t.after(() => fs.rmSync(out, { recursive: true, force: true }));
  const sources = fs.mkdtempSync(path.join(os.tmpdir(), "truediv-licencas-"));
  t.after(() => fs.rmSync(sources, { recursive: true, force: true }));
  const overlayDir = path.join(sources, "overlay");
  const write = (name, data) => {
    fs.mkdirSync(path.dirname(path.join(out, name)), { recursive: true });
    fs.writeFileSync(path.join(out, name), data);
  };
  for (const [name, source] of Object.entries(LICENSES)) {
    const original = path.join(overlayDir, source);
    const data = name.startsWith("engine/") ? Buffer.from(`aviso de ${name}`) : fs.readFileSync(new URL(`../overlay/${source}`, import.meta.url));
    fs.mkdirSync(path.dirname(original), { recursive: true });
    fs.writeFileSync(original, data);
    write(`resources/licenses/${name}`, data);
  }
  for (const name of ["LICENSE.electron.txt", "LICENSES.chromium.html"]) write(name, "aviso");
  const tree = { files: {} };
  for (const name of asar) {
    const parts = name.split("/");
    let node = tree;
    for (const part of parts.slice(0, -1)) node = node.files[part] ??= { files: {} };
    node.files[parts.at(-1)] = { size: 0, offset: "0", ...flags[name] };
  }
  const text = Buffer.from(JSON.stringify(tree));
  const sizes = Buffer.alloc(16);
  [4, text.length + 8, text.length + 4, text.length].forEach((value, i) => sizes.writeUInt32LE(value, i * 4));
  write("resources/app.asar", Buffer.concat([sizes, text]));
  return { out, write, problems: () => packageProblems(out, overlayDir) };
}

test("pacote pronto: com tudo no lugar passa; sem uma licença, vazia ou trocada, o build para", (t) => {
  const { out, write, problems } = unpacked(t);
  assert.deepEqual(problems(), []);
  for (const name of Object.keys(LICENSES)) {
    const file = path.join(out, "resources", "licenses", name);
    const original = fs.readFileSync(file);
    write(`resources/licenses/${name}`, "");
    assert.deepEqual(problems(), [`falta a licença ${name}`]);
    write(`resources/licenses/${name}`, Buffer.concat([original, Buffer.from("x")]));
    assert.deepEqual(problems(), [`a licença ${name} difere do arquivo de origem`]);
    fs.rmSync(file);
    assert.deepEqual(problems(), [`falta a licença ${name}`]);
    write(`resources/licenses/${name}`, original);
  }
  for (const name of ["LICENSE.electron.txt", "LICENSES.chromium.html"]) {
    fs.rmSync(path.join(out, name));
    assert.deepEqual(problems(), [`falta ${name}`]);
    write(name, "aviso");
  }
  assert.deepEqual(problems(), []);
});

test("pacote pronto: dependência, código fora do ASAR, fonte do repositório ou página faltando param o build", (t) => {
  const base = ASAR_FILES;
  const problems = (asar, flags) => unpacked(t, { asar, flags }).problems();
  assert.deepEqual(problems([...base, "node_modules/vue/index.js"]), ["sobra no app.asar: node_modules/vue/index.js"]);
  assert.deepEqual(problems([...base, "src/App.vue", ".env"]), ["sobra no app.asar: src/App.vue", "sobra no app.asar: .env"]);
  assert.deepEqual(problems(base, { "electron/main.cjs": { unpacked: true } }), ["fora da integridade do app.asar: electron/main.cjs"]);
  assert.deepEqual(problems(base.slice(1)), ["falta no app.asar: electron/main.cjs"]);
  assert.deepEqual(problems(base.filter((name) => !name.startsWith("dist"))), ["falta no app.asar: dist/index.html"]);
});

test("pacote pronto: aceita módulos de idiomas e recusa outros arquivos de src", (t) => {
  const asar = ASAR_FILES;
  assert.deepEqual(unpacked(t, { asar }).problems(), []);
  const extras = ["src/App.vue", "src/other.js", "src/i18n/engine-codes.json"];
  assert.deepEqual(unpacked(t, { asar: [...asar, ...extras] }).problems().sort(), extras.sort().map((name) => `sobra no app.asar: ${name}`));
});

test("app.asar requires the root i18n modules and each language entry", (t) => {
  for (const missing of I18N_FILES.filter((name) => path.posix.dirname(name) === "src/i18n")) {
    const asar = ASAR_FILES.filter((name) => name !== missing);
    assert.deepEqual(unpacked(t, { asar }).problems(), [`falta no app.asar: ${missing}`]);
  }
});

test("pacote pronto: o ícone das janelas precisa estar dentro do ASAR", (t) => {
  const icon = "electron/icon.png";
  const missing = unpacked(t, { asar: ASAR_FILES.filter((name) => name !== icon) });
  assert.deepEqual(missing.problems(), [`falta no app.asar: ${icon}`]);
  const outside = unpacked(t, { flags: { [icon]: { unpacked: true } } });
  assert.deepEqual(outside.problems(), [`fora da integridade do app.asar: ${icon}`]);
});

test("pacote pronto: arquivo que o instalador não conhece para o build (senão ele nunca mais seria atualizado)", (t) => {
  const { out, write, problems } = unpacked(t);
  const usual = ["TrueDiv.exe", "ffmpeg.dll", "resources.pak", "icudtl.dat", "locales/pt-BR.pak", "resources/engine/truediv-engine.exe", "resources/engine/_internal/base_library.zip", "resources/engine/_internal/numpy/x.pyd"];
  for (const name of usual) write(name, "x");
  assert.deepEqual(problems(), []);
  const strange = ["leia.txt", "truediv.db", "extras/x.dll", "locales/a.txt", "locales/a/b.pak", "resources/x.json", "resources/engine/x.dll", "resources/engine/data/a.png"];
  const data = ["resources/engine/_internal/truediv.db", "resources/engine/_internal/a.db-wal", "resources/engine/_internal/seed/x.db", "resources/licenses/window.json"];
  for (const name of [...strange, ...data]) {
    write(name, "x");
    assert.deepEqual(problems(), [`o instalador não conhece ${name} (folder.nsh)`]);
    fs.rmSync(path.join(out, name));
  }
  assert.deepEqual(knownNames("resources"), ["app.asar", "elevate.exe", "app-update.yml", "files.txt"]);
  assert.deepEqual(knownNames("engine"), ["truediv-engine.exe"]);
  assert.ok(knownNames("root").includes("TrueDiv.exe") && knownNames("root").includes("Uninstall TrueDiv.exe"));
});

test("pacote pronto: a lista dos arquivos vai em UTF-16, com uma linha por arquivo e o caminho como o Windows escreve", (t) => {
  const { out, write } = unpacked(t);
  write("resources/engine/_internal/João 日本/x.py", "x");
  writeFilesList(out);
  const text = fs.readFileSync(path.join(out, "resources", "files.txt"), "utf16le");
  assert.ok(text.startsWith("\r\n") && text.endsWith("\r\n"));
  const lines = text.slice(2, -2).split("\r\n");
  assert.equal(lines.pop(), "*", "sem a última linha, o instalador ignora a lista (cortada)");
  assert.ok(lines.includes("resources\\engine\\_internal\\João 日本\\x.py"));
  assert.equal(new Set(lines).size, lines.length);
  assert.ok(!lines.some((line) => line.includes("/") || line.includes("files.txt")));
});
