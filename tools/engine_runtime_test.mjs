// Tests for where the overlay starts the engine and writes data: overlay/electron/engine-runtime.cjs, and how it writes:
// atomic-file.cjs (atomic writes), settings-store.cjs (window.json), and engine.log with rotation.
// Run: node --test tools/engine_runtime_test.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { test } from "node:test";
import "./installer_checks.mjs"; // these three run together: installer, package, and page restrictions, CSP, and fuses
import "./package_checks.mjs";
import "./page_lockdown_checks.mjs";

const require = createRequire(import.meta.url);
const { LOG_LINE_MAX, LOG_MAX_BYTES, createLineParser, engineLaunch, engineLogger, useDataFolder } = require("../overlay/electron/engine-runtime.cjs");
const { writeFileAtomic } = require("../overlay/electron/atomic-file.cjs");
const { createSettingsStore } = require("../overlay/electron/settings-store.cjs");

function fakeApp({ packaged, userDataSwitch = false, appData = os.tmpdir() }) {
  const paths = { appData, userData: path.join(appData, "truediv-overlay") };
  return {
    isPackaged: packaged,
    commandLine: { hasSwitch: (name) => userDataSwitch && name === "user-data-dir" },
    getPath: (name) => paths[name],
    setPath: (name, value) => {
      paths[name] = value;
    },
  };
}

test("desenvolvimento: Python da .venv na raiz, com -u e o mesmo protocolo", () => {
  const launch = engineLaunch(fakeApp({ packaged: false }), { root: "C:/repo", demo: false, clientLog: "C:/PoE2/Client.txt" });
  assert.equal(launch.command, path.join("C:/repo", ".venv", "Scripts", "python.exe"));
  assert.deepEqual(launch.args, ["-u", "-m", "truediv.engine", "C:/PoE2/Client.txt", "--json"]);
  assert.equal(launch.cwd, "C:/repo");
  const demo = engineLaunch(fakeApp({ packaged: false }), { root: "C:/repo", demo: true, clientLog: "x" });
  assert.deepEqual(demo.args, ["-u", "-m", "truediv.demo"]);
});

test("desenvolvimento: a pasta de dados do Electron não muda", () => {
  const app = fakeApp({ packaged: false });
  useDataFolder(app);
  assert.equal(path.basename(app.getPath("userData")), "truediv-overlay");
});

test("empacotado: dados em %APPDATA%/TrueDiv e o motor de dentro do pacote rodando lá", () => {
  const appData = fs.mkdtempSync(path.join(os.tmpdir(), "truediv-rt-"));
  const app = fakeApp({ packaged: true, appData });
  useDataFolder(app);
  assert.equal(app.getPath("userData"), path.join(appData, "TrueDiv"));
  process.resourcesPath = "C:/Program Files/TrueDiv/resources";
  const launch = engineLaunch(app, { root: "ignorado", demo: false, clientLog: "C:/PoE2/Client.txt" });
  assert.equal(launch.command, path.join("C:/Program Files/TrueDiv/resources", "engine", "truediv-engine.exe"));
  assert.deepEqual(launch.args, ["engine", "C:/PoE2/Client.txt", "--json"]);
  assert.equal(launch.cwd, path.join(appData, "TrueDiv"));
  assert.ok(fs.existsSync(launch.cwd));
  assert.deepEqual(engineLaunch(app, { root: "", demo: true, clientLog: "x" }).args, ["demo"]);
  fs.rmSync(appData, { recursive: true, force: true });
});

test("empacotado com --user-data-dir explícito: a pasta pedida continua valendo", () => {
  const app = fakeApp({ packaged: true, userDataSwitch: true });
  useDataFolder(app);
  assert.equal(path.basename(app.getPath("userData")), "truediv-overlay");
});

test("linha do motor que não faz parse vai para o log sem o conteúdo, no máximo uma vez por minuto (C2)", () => {
  const lines = [];
  let clock = 0;
  const parse = createLineParser((line) => lines.push(line), () => clock);
  assert.deepEqual(parse('{"type":"state","n":1}'), { type: "state", n: 1 });
  const secret = '{"type":"state","name":"Sessão do jogador","total":Infinity}';
  assert.equal(parse(secret), null);
  assert.equal(parse(secret), null); // same minute: just count it
  assert.equal(lines.length, 1);
  assert.match(lines[0], /descartada \(\d+ caracteres, com Infinity ou NaN; 1 desde o último aviso\)/);
  assert.ok(!lines[0].includes("Sessão do jogador"), "o conteúdo da linha não vai para o log");
  clock = 60000;
  assert.equal(parse("lixo"), null);
  assert.equal(lines.length, 2);
  assert.match(lines[1], /\(4 caracteres; 2 desde o último aviso\)/);
});

// ---------- Atomic write (F19) ----------

const ENOSPC = () => Object.assign(new Error("disco cheio"), { code: "ENOSPC" });

function temporary(t) {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), "truediv-atomic-"));
  t.after(() => fs.rmSync(folder, { recursive: true, force: true }));
  return { folder, file: path.join(folder, "window.json") };
}

// The real fs with one step replaced; `calls` keeps the order.
function fsWith(changes = {}) {
  const calls = [];
  const wrapped = Object.create(fs);
  for (const name of ["openSync", "writeFileSync", "fsyncSync", "closeSync", "renameSync"]) {
    wrapped[name] = (...args) => {
      calls.push(name);
      return (changes[name] ?? fs[name])(...args);
    };
  }
  return { fs: wrapped, calls };
}

test("escrita atômica: temporário na mesma pasta, fsync e só então a troca de nome", (t) => {
  const { folder, file } = temporary(t);
  fs.writeFileSync(file, "antigo");
  const seen = [];
  const h = fsWith({
    renameSync: (from, to) => {
      seen.push(path.dirname(from), fs.readFileSync(from, "utf-8"), fs.readFileSync(to, "utf-8"));
      fs.renameSync(from, to);
    },
  });
  writeFileAtomic(file, "novo", { fs: h.fs });
  assert.deepEqual(h.calls, ["openSync", "writeFileSync", "fsyncSync", "closeSync", "renameSync"]);
  assert.deepEqual(seen, [folder, "novo", "antigo"], "na hora da troca, os dois arquivos estão inteiros");
  assert.equal(fs.readFileSync(file, "utf-8"), "novo");
  assert.deepEqual(fs.readdirSync(folder), ["window.json"]);
});

test("escrita atômica: falha em qualquer passo deixa o arquivo antigo inteiro e nenhum temporário", (t) => {
  const { folder, file } = temporary(t);
  fs.writeFileSync(file, "antigo");
  const half = (fd) => {
    fs.writeFileSync(fd, "no");
    throw ENOSPC();
  };
  const fail = () => {
    throw ENOSPC();
  };
  for (const step of [{ openSync: fail }, { writeFileSync: half }, { fsyncSync: fail }, { renameSync: fail }]) {
    assert.throws(() => writeFileAtomic(file, "novo", { fs: fsWith(step).fs }), /disco cheio/, Object.keys(step)[0]);
    assert.equal(fs.readFileSync(file, "utf-8"), "antigo", Object.keys(step)[0]);
    assert.deepEqual(fs.readdirSync(folder), ["window.json"], Object.keys(step)[0]);
  }
});

test("escrita atômica: antivírus com o arquivo aberto por um instante não perde a gravação; para sempre, desiste", (t) => {
  const { file } = temporary(t);
  const busy = (times) => {
    let left = times;
    return (from, to) => {
      if (left-- > 0) throw Object.assign(new Error("em uso"), { code: "EPERM" });
      fs.renameSync(from, to);
    };
  };
  const waits = [];
  writeFileAtomic(file, "novo", { fs: fsWith({ renameSync: busy(3) }).fs, wait: (ms) => waits.push(ms) });
  assert.equal(fs.readFileSync(file, "utf-8"), "novo");
  assert.equal(waits.length, 3);
  assert.throws(() => writeFileAtomic(file, "outro", { fs: fsWith({ renameSync: busy(1000) }).fs, wait: () => {} }), /em uso/);
  assert.equal(fs.readFileSync(file, "utf-8"), "novo");
});

test("escrita atômica: só o arquivo em uso é tentado de novo; disco cheio desiste na hora", (t) => {
  const { file } = temporary(t);
  const waits = [];
  const full = fsWith({
    renameSync: () => {
      throw ENOSPC();
    },
  });
  assert.throws(() => writeFileAtomic(file, "novo", { fs: full.fs, wait: (ms) => waits.push(ms) }), /disco cheio/);
  assert.deepEqual(waits, []);
});

test("pasta que não existe: a escrita atômica falha e não a cria; o window.json cria a dele", (t) => {
  const { file } = temporary(t);
  const gone = path.join(path.dirname(file), "sumiu", "x.csv");
  assert.throws(() => writeFileAtomic(gone, "a;b"), /ENOENT/);
  assert.equal(fs.existsSync(path.dirname(gone)), false);
  const settings = path.join(path.dirname(file), "dados", "window.json");
  assert.equal(createSettingsStore({ file: () => settings }).save({ mode: "compact" }), true);
  assert.deepEqual(JSON.parse(fs.readFileSync(settings, "utf8")), { mode: "compact" });
});

// ---------- window.json ----------

function store(t, options = {}) {
  const { folder, file } = temporary(t);
  const logs = [];
  const open = (extra = {}) => createSettingsStore({ file: () => file, log: (line) => logs.push(line), ...options, ...extra });
  return { folder, file, logs, open, onDisk: () => JSON.parse(fs.readFileSync(file, "utf-8")) };
}

test("window.json: junta o que muda ao que já estava, e outra abertura lê o mesmo", (t) => {
  const s = store(t);
  const first = s.open();
  assert.deepEqual(first.load(), {}, "primeira abertura");
  assert.equal(first.save({ clientLog: "D:\\PoE2\\logs\\Client.txt", mode: "compact" }), true);
  assert.equal(first.save({ mode: "minimal" }), true);
  assert.deepEqual(s.open().load(), { clientLog: "D:\\PoE2\\logs\\Client.txt", mode: "minimal" });
  first.load().mode = "alterado por fora";
  assert.equal(first.load().mode, "minimal");
});

test("window.json: disco cheio não lança, não perde o arquivo e o valor vale até fechar o app", (t) => {
  const s = store(t);
  s.open().save({ clientLog: "C:\\antigo.txt", mode: "extended" });
  const full = s.open({
    write: () => {
      throw ENOSPC();
    },
  });
  assert.equal(full.save({ clientLog: "D:\\novo.txt" }), false);
  assert.equal(full.load().clientLog, "D:\\novo.txt", "o motor que reiniciar agora lê o escolhido");
  assert.deepEqual(s.onDisk(), { clientLog: "C:\\antigo.txt", mode: "extended" });
  assert.ok(s.logs.some((line) => line.includes("ENOSPC")));
});

test("window.json cortado, vazio ou que não é objeto: guardado de lado, nunca apagado, e o app abre", (t) => {
  for (const text of ['{"clientLog": "D:', "", "[1]", "null", '"texto"', "\u0000\u0000\u0000"]) {
    const s = store(t, { now: () => new Date("2026-11-30T12:00:00.000Z") });
    fs.writeFileSync(s.file, text);
    const settings = s.open();
    assert.deepEqual(settings.load(), {}, JSON.stringify(text));
    assert.equal(fs.readFileSync(`${s.file}.corrupt-20261130T120000Z`, "utf-8"), text);
    assert.equal(settings.save({ mode: "compact" }), true);
    assert.deepEqual(s.onDisk(), { mode: "compact" });
  }
});

test("window.json bloqueado agora (antivírus, OneDrive) não é ausente: não é sobrescrito, e o que mudou entra quando ele abre", (t) => {
  const s = store(t);
  s.open().save({ clientLog: "D:\\PoE2\\logs\\Client.txt" });
  let locked = true;
  const blocked = Object.assign(Object.create(fs), {
    readFileSync: (...args) => {
      if (locked) throw Object.assign(new Error("em uso"), { code: "EBUSY" });
      return fs.readFileSync(...args);
    },
  });
  const settings = s.open({ fs: blocked });
  assert.deepEqual(settings.load(), {});
  assert.equal(settings.save({ mode: "compact" }), false);
  assert.deepEqual(s.onDisk(), { clientLog: "D:\\PoE2\\logs\\Client.txt" }, "intacto");
  assert.equal(settings.load().mode, "compact");
  locked = false;
  assert.equal(settings.save({ dashboardZoom: 1.5 }), true);
  assert.deepEqual(s.onDisk(), { clientLog: "D:\\PoE2\\logs\\Client.txt", mode: "compact", dashboardZoom: 1.5 });
  assert.equal(s.logs.length, 1, "um aviso, não um por leitura");
});

test("window.json bloqueado na abertura: o que o app achou sozinho cede ao que o jogador escolheu, quando o arquivo abre", (t) => {
  const opened = (text) => {
    const s = store(t);
    fs.writeFileSync(s.file, JSON.stringify(text));
    let locked = true;
    const blocked = Object.assign(Object.create(fs), {
      readFileSync: (...args) => {
        if (locked) throw Object.assign(new Error("em uso"), { code: "EBUSY" });
        return fs.readFileSync(...args);
      },
    });
    return { s, settings: s.open({ fs: blocked }), unlock: () => (locked = false) };
  };
  const found = { clientLog: "C:\\achado", clientLogFrom: "search" };
  const h = opened({ clientLog: "D:\\escolhido", mode: "minimal" });
  assert.equal(h.settings.save(found, { weak: true }), false);
  assert.equal(h.settings.load().clientLog, "C:\\achado", "enquanto isso, o motor lê o achado");
  h.unlock();
  assert.deepEqual(h.settings.load(), { clientLog: "D:\\escolhido", mode: "minimal" }, "nem a origem do achado vaza para o escolhido");
  h.settings.save({ dashboardZoom: 2 });
  assert.deepEqual(h.s.onDisk(), { clientLog: "D:\\escolhido", mode: "minimal", dashboardZoom: 2 });
  // What the player did in the meantime takes precedence over the disk; if nothing is on disk, the detected value stays.
  const chosen = opened({ clientLog: "D:\\antigo", mode: "minimal" });
  chosen.settings.save(found, { weak: true });
  chosen.settings.save({ clientLog: "E:\\novo", clientLogFrom: "player" });
  assert.equal(chosen.settings.load().clientLog, "E:\\novo");
  chosen.unlock();
  assert.deepEqual(chosen.settings.load(), { clientLog: "E:\\novo", mode: "minimal", clientLogFrom: "player" });
  const empty = opened({ mode: "compact" });
  empty.settings.save(found, { weak: true });
  empty.unlock();
  assert.deepEqual(empty.settings.load(), { mode: "compact", ...found });
});

test("window.json aberto: o achado pelo app é gravado normalmente", (t) => {
  const s = store(t);
  const settings = s.open();
  settings.save({ clientLog: "C:\\a" });
  assert.equal(settings.save({ clientLog: "C:\\b", clientLogFrom: "search" }, { weak: true }), true);
  assert.equal(s.onDisk().clientLog, "C:\\b");
});

test("window.json estragado que não pôde ser posto de lado não é sobrescrito", (t) => {
  const s = store(t);
  fs.writeFileSync(s.file, "{cortado");
  const stuck = Object.assign(Object.create(fs), {
    renameSync: () => {
      throw Object.assign(new Error("em uso"), { code: "EPERM" });
    },
  });
  assert.equal(s.open({ fs: stuck }).save({ mode: "compact" }), false);
  assert.equal(fs.readFileSync(s.file, "utf-8"), "{cortado");
});

test("window.json com BOM (editado à mão no Bloco de Notas) é lido", (t) => {
  const s = store(t);
  fs.writeFileSync(s.file, '\ufeff{"mode": "minimal"}');
  assert.deepEqual(s.open().load(), { mode: "minimal" });
});

// ---------- engine.log ----------

function logger(t) {
  const { folder } = temporary(t);
  const file = path.join(folder, "TrueDiv", "logs", "engine.log");
  const app = fakeApp({ packaged: true, appData: folder });
  useDataFolder(app);
  return { file, open: () => engineLogger(app), size: (name = file) => fs.statSync(name).size };
}

test("engine.log: gira dentro da função de escrita, sem esperar a próxima abertura (F13)", (t) => {
  const h = logger(t);
  const log = h.open();
  const line = "x".repeat(LOG_LINE_MAX - 100);
  const writes = Math.ceil((2.5 * LOG_MAX_BYTES) / line.length);
  for (let i = 0; i < writes; i += 1) log(`${i} ${line}`);
  assert.ok(h.size() <= LOG_MAX_BYTES, `engine.log com ${h.size()} bytes`);
  assert.ok(h.size(`${h.file}.1`) <= LOG_MAX_BYTES);
  assert.deepEqual(fs.readdirSync(path.dirname(h.file)).sort(), ["engine.log", "engine.log.1"]);
  const last = fs.readFileSync(h.file, "utf-8").trim().split("\n").at(-1);
  assert.match(last, new RegExp(`^\\S+ ${writes - 1} x`), "a última linha é a última escrita");
});

test("engine.log: continua de onde a abertura anterior parou, e já cheio gira na primeira linha", (t) => {
  const h = logger(t);
  h.open()("primeira");
  h.open()("segunda");
  assert.equal(fs.readFileSync(h.file, "utf-8").trim().split("\n").length, 2);
  fs.writeFileSync(h.file, "y".repeat(LOG_MAX_BYTES));
  h.open()("terceira");
  assert.match(fs.readFileSync(h.file, "utf-8"), /^\S+ terceira\n$/);
  assert.equal(h.size(`${h.file}.1`), LOG_MAX_BYTES);
});

test("engine.log: uma linha enorme é cortada, e o nome não some se a pasta não puder ser criada", (t) => {
  const h = logger(t);
  const log = h.open();
  log("z".repeat(5 * LOG_MAX_BYTES));
  assert.ok(h.size() < LOG_LINE_MAX + 200);
  assert.match(fs.readFileSync(h.file, "utf-8"), /cortada: \d+ caracteres/);
  const { folder } = temporary(t);
  fs.writeFileSync(path.join(folder, "TrueDiv"), "um arquivo no lugar da pasta");
  const app = fakeApp({ packaged: true, appData: folder });
  useDataFolder(app);
  engineLogger(app)("não derruba o app");
});

test("engine.log: com o .1 preso por outro programa, o atual recomeça em vez de crescer sem fim", (t) => {
  const h = logger(t);
  const log = h.open();
  log("começo");
  fs.mkdirSync(`${h.file}.1`); // a folder in place of .1: rename fails
  for (let i = 0; i < Math.ceil((2 * LOG_MAX_BYTES) / LOG_LINE_MAX) + 1; i += 1) log("w".repeat(LOG_LINE_MAX));
  assert.ok(h.size() <= LOG_MAX_BYTES, `engine.log com ${h.size()} bytes`);
});

test("engine.log: depois de uma falha de escrita, o tamanho é conferido de novo (outro programa pode ter mexido nele)", (t) => {
  const h = logger(t);
  const log = h.open();
  log("primeira");
  const folder = path.dirname(h.file);
  fs.renameSync(folder, `${folder}-fora`);
  fs.writeFileSync(folder, "no lugar da pasta");
  log("não grava");
  fs.unlinkSync(folder);
  fs.renameSync(`${folder}-fora`, folder);
  fs.writeFileSync(h.file, "y".repeat(LOG_MAX_BYTES));
  log("gira");
  assert.ok(h.size() < 200);
  assert.equal(h.size(`${h.file}.1`), LOG_MAX_BYTES);
});
