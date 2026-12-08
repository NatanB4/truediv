// Client.txt detection and selection tests: overlay/electron/client-log.cjs, client-log-setup.cjs, and
// overlay/src/clientLog.js, with a fake disk and registry. Run: node --test tools/client_log_test.mjs
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import { clientLogNeed, clientLogState, installHint } from "../overlay/src/clientLog.js";
import { fakeFs, setup, steamLog } from "./client_log_kit.mjs";
import "./client_log_choice_checks.mjs"; // the player's choice, the search, and the denied kill are tested together

const require = createRequire(import.meta.url);
const log = require("../overlay/electron/client-log.cjs");
const { DEFAULT_LOG, detectClientLog, isLocalPath, parseLibraryFolders, readWindowsRegistry, regKeys, regValues, validateClientLog, windowsDir } = log;
const { MESSAGES } = require("../overlay/electron/client-log-setup.cjs");

const registry = (value) => async () => value;
const VDF = `"libraryfolders"
{
\t"0"
\t{
\t\t"path"\t\t"C:\\\\Program Files (x86)\\\\Steam"
\t\t"apps"\t\t{ "730"\t\t"1" }
\t}
\t"1"
\t{
\t\t"path"\t\t"D:\\\\SteamLibrary"
\t\t"apps"\t\t{ "2694490"\t\t"1" }
\t}
\t"2"
\t{
\t\t"path"\t\t"E:\\\\Jogos\\\\Steam"
\t}
}`;

test("libraryfolders.vdf: os caminhos das bibliotecas, com as barras desescapadas", () => {
  assert.deepEqual(parseLibraryFolders(VDF), ["C:\\Program Files (x86)\\Steam", "D:\\SteamLibrary", "E:\\Jogos\\Steam"]);
  assert.deepEqual(parseLibraryFolders(""), []);
  assert.deepEqual(parseLibraryFolders(null), []);
});

test("arquivo enorme no lugar do libraryfolders.vdf não é lido para a memória", async () => {
  const folder = mkdtempSync(path.join(tmpdir(), "truediv-vdf-"));
  const file = path.join(folder, "libraryfolders.vdf");
  writeFileSync(file, VDF);
  assert.equal(await log.readSmallFile(file), VDF);
  writeFileSync(file, Buffer.alloc(1024 * 1024 + 1, 32));
  await assert.rejects(log.readSmallFile(file), /grande demais/);
  rmSync(folder, { recursive: true });
});

test("Steam pelo registro: bibliotecas em D: e E:, fica o Client.txt modificado por último", async () => {
  const fs = fakeFs({
    "C:\\Steam\\steamapps\\libraryfolders.vdf": { content: VDF.replace("C:\\\\Program Files (x86)\\\\Steam", "C:\\\\Steam") },
    [steamLog("D:\\SteamLibrary")]: { mtimeMs: 100 },
    [steamLog("E:\\Jogos\\Steam")]: { mtimeMs: 200 },
  });
  // SteamPath in HKCU comes with forward slashes and lowercase.
  const result = await detectClientLog({ fs, readRegistry: registry({ steam: ["c:/steam"], installs: [] }), drives: [] });
  assert.equal(result.path, steamLog("E:\\Jogos\\Steam"));
  assert.equal(result.candidates.length, 2);
  assert.equal(result.timedOut, false);
});

test("a ordem dos achados não importa: o mais recente vence", async () => {
  const fs = fakeFs({
    "C:\\Steam\\steamapps\\libraryfolders.vdf": { content: VDF },
    [steamLog("D:\\SteamLibrary")]: { mtimeMs: 900 },
    [steamLog("E:\\Jogos\\Steam")]: { mtimeMs: 200 },
  });
  const result = await detectClientLog({ fs, readRegistry: registry({ steam: ["C:\\Steam"] }), drives: [] });
  assert.equal(result.path, steamLog("D:\\SteamLibrary"));
});

test("cliente da GGG: InstallLocation da chave de desinstalação", async () => {
  const log = "F:\\Jogos\\GGG\\Path of Exile 2\\logs\\Client.txt";
  const fs = fakeFs({ [log]: { mtimeMs: 5 } });
  const result = await detectClientLog({ fs, readRegistry: registry({ steam: [], installs: ["F:\\Jogos\\GGG\\Path of Exile 2\\"] }), drives: [] });
  assert.equal(result.path, log);
});

test("sem registro: caminhos comuns em cada disco (GGG, SteamLibrary, Games)", async () => {
  const ggg = "D:\\Program Files (x86)\\Grinding Gear Games\\Path of Exile 2\\logs\\Client.txt";
  const games = "E:\\Games\\Path of Exile 2\\logs\\Client.txt";
  const fs = fakeFs({ [ggg]: { mtimeMs: 10 }, [games]: { mtimeMs: 20 } });
  const result = await detectClientLog({ fs, readRegistry: async () => Promise.reject(new Error("sem reg")), drives: ["C:\\", "D:\\", "E:\\"] });
  assert.equal(result.path, games);
  assert.deepEqual(result.candidates.sort(), [ggg, games].sort());
});

test("pasta do jogo sem Client.txt (o jogo nunca rodou): path nulo e a pasta em installs", async () => {
  const dir = "D:\\SteamLibrary\\steamapps\\common\\Path of Exile 2";
  const fs = fakeFs({}, [dir]);
  const result = await detectClientLog({ fs, readRegistry: registry({}), drives: ["D:\\"] });
  assert.equal(result.path, null);
  assert.deepEqual(result.installs, [dir]);
});

test("cliente coreano: KakaoClient.txt na pasta logs é achado; o mais recente dos dois nomes vence", async () => {
  const dir = "E:\\Kakao\\Path of Exile 2";
  const kakao = `${dir}\\logs\\KakaoClient.txt`;
  const only = await detectClientLog({ fs: fakeFs({ [kakao]: { mtimeMs: 5 } }), readRegistry: registry({ installs: [dir] }), drives: [] });
  assert.equal(only.path, kakao);
  assert.deepEqual(only.installs, [], "achou o log: a pasta não vira 'jogo sem log'");
  const steam = steamLog("D:\\SteamLibrary");
  const both = await detectClientLog({
    fs: fakeFs({ [kakao]: { mtimeMs: 5 }, [steam]: { mtimeMs: 9 } }),
    readRegistry: registry({ steam: [], installs: [dir] }),
    drives: ["D:\\"],
  });
  assert.equal(both.path, steam);
  assert.equal(both.candidates.length, 2);
  // A log name in the game folder that is neither of the two: does not count.
  const other = await detectClientLog({ fs: fakeFs({ [`${dir}\\logs\\Outro.txt`]: {} }), readRegistry: registry({ installs: [dir] }), drives: [] });
  assert.equal(other.path, null);
  assert.deepEqual(other.installs, [dir]);
});

test("disco que não responde: devolve dentro do prazo, com timedOut", async () => {
  const fs = { stat: () => new Promise(() => {}), readFile: () => new Promise(() => {}) };
  const started = Date.now();
  const result = await detectClientLog({ fs, readRegistry: registry({}), drives: ["Z:\\"], timeoutMs: 50 });
  assert.equal(result.timedOut, true);
  assert.equal(result.path, null);
  assert.ok(Date.now() - started < 1000);
});

test("caminho UNC do registro ou do VDF é ignorado (nem stat nem leitura fora do disco local)", async () => {
  const vdf = `"libraryfolders" { "0" { "path" "\\\\\\\\nas\\\\steam" } "1" { "path" "D:\\\\SteamLibrary" } }`;
  const fs = fakeFs({ "C:\\Steam\\steamapps\\libraryfolders.vdf": { content: vdf }, [steamLog("D:\\SteamLibrary")]: { mtimeMs: 1 } });
  const result = await detectClientLog({
    fs,
    readRegistry: registry({ steam: ["C:\\Steam", "\\\\server\\Steam"], installs: ["\\\\host\\share\\Path of Exile 2"] }),
    drives: [],
  });
  assert.equal(result.path, steamLog("D:\\SteamLibrary"));
  assert.deepEqual(
    fs.touched.filter((p) => p.startsWith("\\\\")),
    [],
  );
  assert.equal(isLocalPath("D:\\Jogos"), true);
  assert.equal(isLocalPath("d:/jogos"), true);
  assert.equal(isLocalPath("\\\\nas\\steam"), false);
  assert.equal(isLocalPath("//nas/steam"), false);
  assert.equal(isLocalPath("Jogos\\Steam"), false);
});

test("disco cuja raiz não responde: os caminhos comuns dele nem são testados", async () => {
  const fs = fakeFs({ "D:\\Games\\Path of Exile 2\\logs\\Client.txt": { mtimeMs: 3 } });
  const result = await detectClientLog({ fs, readRegistry: registry({}), drives: ["D:\\", "Z:\\"] });
  assert.equal(result.path, "D:\\Games\\Path of Exile 2\\logs\\Client.txt");
  assert.deepEqual(
    fs.touched.filter((p) => p.toUpperCase().startsWith("Z:")),
    ["Z:\\"],
  );
});

test("raiz pendurada (Z: por 10 s) não esconde o jogo que o registro já apontou", async () => {
  const dir = "D:\\Jogos\\Path of Exile 2";
  const base = fakeFs({ [`${dir}\\logs\\Client.txt`]: { mtimeMs: 7 } });
  const fs = {
    ...base,
    stat: (p) =>
      p.toUpperCase().startsWith("Z:") ? new Promise((resolve) => setTimeout(() => resolve({ isFile: () => false, isDirectory: () => true }), 10_000).unref()) : base.stat(p),
  };
  const drives = ["C:\\", "D:\\", "Z:\\"];
  const started = Date.now();
  const result = await detectClientLog({ fs, readRegistry: registry({ installs: [dir] }), drives });
  const elapsed = Date.now() - started;
  assert.equal(result.path, `${dir}\\logs\\Client.txt`);
  assert.equal(result.timedOut, false, "a raiz pendurada conta como disco fora depois do prazo curto");
  assert.ok(elapsed < 1500, `achou em ${elapsed} ms (prazo da busca: 2500 ms)`);
});

test("reg.exe da pasta do Windows conferida, nunca de um windir estranho", () => {
  assert.equal(windowsDir({ windir: "D:\\Windows" }), "D:\\Windows");
  assert.equal(windowsDir({ windir: "\\\\evil\\share" }), "C:\\Windows");
  assert.equal(windowsDir({ windir: "C:\\Temp\\Windows" }), "C:\\Windows");
  assert.equal(windowsDir({}), "C:\\Windows");
});

test("validação: o nome tem que ser Client.txt; fora de uma pasta logs só avisa", () => {
  assert.deepEqual(validateClientLog("C:\\Program Files (x86)\\Grinding Gear Games\\Path of Exile\\logs\\Client.txt"), { ok: true, warning: "game" });
  assert.deepEqual(validateClientLog("D:\\SteamLibrary\\steamapps\\common\\Path of Exile 2\\logs\\Client.txt"), { ok: true });
  assert.deepEqual(validateClientLog("D:\\PoE2\\logs\\Client.txt"), { ok: true });
  assert.deepEqual(validateClientLog("D:\\PoE2\\LOGS\\client.TXT"), { ok: true });
  assert.deepEqual(validateClientLog("D:\\PoE2\\Client.txt"), { ok: true, warning: "folder" });
  assert.deepEqual(validateClientLog("D:\\PoE2\\logs\\KakaoClient.txt"), { ok: true }, "cliente coreano (Kakao)");
  assert.deepEqual(validateClientLog("D:\\PoE2\\logs\\kakaoclient.TXT"), { ok: true });
  assert.deepEqual(validateClientLog("D:\\PoE2\\KakaoClient.txt"), { ok: true, warning: "folder" });
  assert.deepEqual(validateClientLog("D:\\PoE2\\logs\\SteamClient.txt"), { ok: false, error: "name" });
  assert.deepEqual(validateClientLog("D:\\PoE2\\logs\\KakaoClient.txt.bak"), { ok: false, error: "name" });
  assert.deepEqual(validateClientLog("D:\\PoE2\\logs\\Client.txt.bak"), { ok: false, error: "name" });
  assert.deepEqual(validateClientLog(""), { ok: false, error: "name" });
  assert.deepEqual(validateClientLog(undefined), { ok: false, error: "name" });
});

const UNINSTALL_OUT = `
HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\Steam App 2694490
    DisplayName    REG_SZ    Path of Exile 2

Fim da pesquisa: 1 correspondência(s) encontrada(s).
`;

test("saída do reg.exe: chaves e valores", () => {
  assert.deepEqual(regKeys(UNINSTALL_OUT), ["HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\Steam App 2694490"]);
  const out = "\r\nHKEY_CURRENT_USER\\Software\\Valve\\Steam\r\n    SteamPath    REG_SZ    c:/program files (x86)/steam\r\n";
  assert.deepEqual(regValues(out, "SteamPath"), ["c:/program files (x86)/steam"]);
  assert.deepEqual(regValues(out, "InstallPath"), []);
});

test("registro: Steam e a instalação do PoE 2 achada pela chave de desinstalação", async () => {
  const calls = [];
  const run = (_cmd, args, _options, callback) => {
    calls.push(args);
    const target = args[1];
    if (target.endsWith("Valve\\Steam") && args.includes("SteamPath")) return callback(null, "    SteamPath    REG_SZ    c:/steam\r\n");
    if (target.startsWith("HKLM\\SOFTWARE\\Microsoft") && args.includes("/f")) return callback(null, UNINSTALL_OUT);
    if (target.includes("Steam App 2694490")) return callback(null, "    InstallLocation    REG_SZ    D:\\SteamLibrary\\steamapps\\common\\Path of Exile 2\r\n");
    return callback(new Error("não achou"), "");
  };
  const result = await readWindowsRegistry(run);
  assert.deepEqual(result, { steam: ["c:/steam"], installs: ["D:\\SteamLibrary\\steamapps\\common\\Path of Exile 2"] });
  assert.ok(calls.every((args) => args[0] === "query"), "reg.exe só com query");
});

test("abertura com o caminho salvo existente: não procura", async () => {
  let searched = 0;
  const log = "D:\\PoE2\\logs\\Client.txt";
  const { api } = setup({ settings: { clientLog: log }, files: { [log]: {} }, detect: async () => (searched++, { path: null }) });
  assert.equal(await api.startup(), false);
  assert.equal(searched, 0);
  assert.equal(api.current(), log);
});

test("primeira abertura: procura, salva o achado e não reinicia (o motor ainda não subiu)", async () => {
  const found = steamLog("E:\\SteamLibrary");
  const { api, saved, calls } = setup({ files: { [found]: {} }, detect: async () => ({ path: found, installs: [] }) });
  assert.equal(api.current(), DEFAULT_LOG);
  assert.equal(await api.startup(), false);
  assert.equal(saved.clientLog, found);
  assert.equal(calls.restart, 0);
  assert.equal(calls.sent.at(-1)[0], "client-log");
  assert.equal(calls.sent.at(-1)[1].exists, true);
});

test("caminho salvo sumiu e nada achado: abertura pede o passo de primeiro uso", async () => {
  const { api, calls } = setup({ settings: { clientLog: "Z:\\sumiu\\logs\\Client.txt" } });
  assert.equal(await api.startup(), true);
  assert.equal(calls.saves.length, 0);
  const status = await api.status();
  assert.equal(status.exists, false);
  assert.equal(clientLogNeed(status), "missing");
});

for (const exists of [true, false]) {
  test(`o aviso do Client.txt ${exists ? "vazio" : "ausente"} desaparece quando o motor lê o log`, async () => {
    const path = "D:\\PoE2\\logs\\Client.txt";
    let size = exists ? 0 : null;
    const { api, calls } = setup({
      env: { TRUEDIV_CLIENT_LOG: path },
      stat: async () => (size === null ? null : { isFile: () => true, size }),
    });
    api.forLaunch();
    assert.equal(clientLogNeed(await api.status()), exists ? "empty" : "missing");
    api.onState?.({ health: { log: { path, ok: true, last_data_at: null } } });
    assert.equal(calls.sent.length, 0);
    size = 120;
    await api.onState?.({ health: { log: { path, ok: true, last_data_at: "2026-12-04T20:00:00Z" } } });
    assert.equal(calls.sent.at(-1)?.[0], "client-log");
    assert.equal(clientLogNeed(calls.sent.at(-1)[1]), null);
    await api.onState({ health: { log: { path, ok: true, last_data_at: "2026-12-04T20:01:00Z" } } });
    assert.equal(calls.sent.length, 1);
  });
}

test("o aviso acompanha um Client.txt que some, volta vazio e volta a receber linhas", async () => {
  const path = "D:\\PoE2\\logs\\Client.txt";
  let size = 120;
  const { api, calls } = setup({
    env: { TRUEDIV_CLIENT_LOG: path },
    stat: async () => (size === null ? null : { isFile: () => true, size }),
  });
  api.forLaunch();
  const report = (status, last_data_at) => api.onState({ health: { log: { path, status, ok: status === "reading", last_data_at } } });
  const warning = () => clientLogNeed(calls.sent.at(-1)?.[1]);
  const before = "2026-12-04T20:00:00Z";
  await report("reading", before);
  assert.equal(warning(), null);
  size = null;
  await report("missing", before);
  assert.equal(warning(), "missing");
  size = 0;
  await report("reading", null);
  assert.equal(warning(), "empty");
  size = 180;
  await report("reading", "2026-12-04T20:01:00Z");
  assert.equal(warning(), null);
});

for (const lookup of ["engine", "dashboard"]) {
  test(`um stat atrasado de ${lookup} não substitui a leitura atual do Client.txt`, async () => {
    const path = "D:\\PoE2\\logs\\Client.txt";
    let completeMissing;
    const missing = new Promise((resolve) => (completeMissing = resolve));
    const ready = { isFile: () => true, size: 180 };
    let snapshot = Promise.resolve(ready);
    const { api, calls, handlers } = setup({ env: { TRUEDIV_CLIENT_LOG: path }, stat: () => snapshot });
    api.forLaunch();
    const report = (status) =>
      api.onState({ health: { log: { path, status, ok: status === "reading", last_data_at: "2026-12-04T20:00:00Z" } } });

    await report("reading");
    if (lookup === "dashboard") await report("missing");
    snapshot = missing;
    const older = lookup === "engine" ? report("missing") : handlers["client-log-status"]("dashboard");
    const count = calls.sent.length;
    snapshot = Promise.resolve(ready);
    await report("reading");
    assert.equal(calls.sent.length, count + 1);
    const current = calls.sent.at(-1);
    assert.equal(current[1].exists, true);

    completeMissing(null);
    assert.equal((await older) ?? null, null);
    assert.equal(calls.sent.at(-1), current);
  });
}

test("Procurar de novo com o motor rodando: salva e reinicia; mesmo caminho não reinicia", async () => {
  const found = steamLog("D:\\SteamLibrary");
  let answer = null;
  const { api, handlers, saved, calls } = setup({ settings: { clientLog: "Z:\\x\\logs\\Client.txt" }, files: { [found]: {} }, detect: async () => ({ path: answer }) });
  assert.equal(await api.startup(), true); // nothing found on launch; the engine starts afterward
  assert.deepEqual(await handlers["find-client-log"]("dashboard"), { ok: false, message: MESSAGES.notFound });
  answer = found; // the player installed or opened the game
  assert.deepEqual(await handlers["find-client-log"]("dashboard"), { ok: true, message: MESSAGES.found(found) });
  assert.equal(saved.clientLog, found);
  assert.equal(calls.restart, 1);
  await handlers["find-client-log"]("dashboard");
  assert.equal(calls.restart, 1, "mesmo caminho: sem reinício");
  assert.equal((await handlers["find-client-log"]("overlay")).ok, false, "só a dashboard pede");
});

test("escolher o arquivo: nome errado não salva; fora de logs salva com aviso e reinicia", async () => {
  const wrong = setup({ pick: "D:\\PoE2\\logs\\LatestClient.log" });
  await wrong.api.startup();
  assert.deepEqual(await wrong.handlers["choose-client-log"]("dashboard"), { ok: false, message: MESSAGES.wrongName });
  assert.equal(wrong.calls.saves.length, 0);

  const loose = setup({ pick: "D:\\PoE2\\Client.txt" });
  await loose.api.startup();
  assert.deepEqual(await loose.handlers["choose-client-log"]("dashboard"), { ok: true, message: MESSAGES.notLogs });
  assert.equal(loose.saved.clientLog, "D:\\PoE2\\Client.txt");
  assert.equal(loose.calls.restart, 1);

  const poe1 = setup({ pick: "C:\\Grinding Gear Games\\Path of Exile\\logs\\Client.txt" });
  await poe1.api.startup();
  assert.deepEqual(await poe1.handlers["choose-client-log"]("dashboard"), { ok: true, message: MESSAGES.otherGame });
  assert.equal(poe1.saved.clientLog, "C:\\Grinding Gear Games\\Path of Exile\\logs\\Client.txt", "avisa, mas aceita");

  const good = setup({ pick: "D:\\PoE2\\logs\\Client.txt", demo: true });
  await good.api.startup();
  assert.deepEqual(await good.handlers["choose-client-log"]("dashboard"), { ok: true, message: MESSAGES.chosen("D:\\PoE2\\logs\\Client.txt") });
  assert.equal(good.calls.restart, 0, "o demo não lê o Client.txt: não reinicia");
  assert.equal((await good.handlers["choose-client-log"]("overlay")).ok, false);
});

test("TRUEDIV_CLIENT_LOG tem prioridade: não procura; TRUEDIV_NO_LOG_SEARCH força o não achou", async () => {
  let searched = 0;
  const forced = setup({ env: { TRUEDIV_CLIENT_LOG: "Q:\\logs\\Client.txt" }, detect: async () => (searched++, { path: "x" }) });
  assert.equal(await forced.api.startup(), false);
  assert.equal(searched, 0);
  assert.equal(forced.api.current(), "Q:\\logs\\Client.txt");
  assert.equal((await forced.handlers["find-client-log"]("dashboard")).ok, false);

  const none = setup({ env: { TRUEDIV_NO_LOG_SEARCH: "1" }, detect: async () => (searched++, { path: "x" }) });
  assert.equal(await none.api.startup(), true);
  assert.equal(searched, 0);
});

test("TRUEDIV_NO_LOG_SEARCH com o jogo no caminho padrão: só mostra o passo com um caminho salvo inexistente", async () => {
  const fresh = setup({ env: { TRUEDIV_NO_LOG_SEARCH: "1" }, files: { [DEFAULT_LOG]: {} } });
  assert.equal(await fresh.api.startup(), false, "perfil novo: vale o caminho padrão, que existe");
  const gone = setup({ env: { TRUEDIV_NO_LOG_SEARCH: "1" }, settings: { clientLog: "Z:\\nada\\logs\\Client.txt" }, files: { [DEFAULT_LOG]: {} } });
  assert.equal(await gone.api.startup(), true);
  assert.equal(clientLogNeed(await gone.api.status()), "missing");
});

test("abertura com prazo: disco que não responde não segura o motor, e o achado tardio reinicia", async () => {
  let release;
  const late = new Promise((resolve) => (release = resolve));
  const found = steamLog("D:\\SteamLibrary");
  const { api, calls, saved } = setup({ files: { [found]: {} }, detect: () => late });
  const started = Date.now();
  assert.equal(await api.startup(30), false);
  assert.ok(Date.now() - started < 1000);
  release({ path: found, installs: [] });
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(saved.clientLog, found);
  assert.equal(calls.restart, 1, "o motor já subiu com o caminho antigo: relê o achado");
});

test("dashboard: o que mostrar para cada estado do Client.txt", () => {
  assert.equal(clientLogNeed(null), null);
  assert.equal(clientLogNeed({ path: "a", exists: false }), "missing");
  assert.equal(clientLogNeed({ path: "a", exists: true, size: 0 }), "empty");
  assert.equal(clientLogNeed({ path: "a", exists: true, size: 120 }), null);
  assert.equal(installHint({ search: { installs: ["D:\\PoE2"] } }), "D:\\PoE2");
  assert.equal(installHint({ search: null }), null);
  assert.equal(clientLogState({ path: "a", exists: true, size: 5, source: "saved" }).ok, true);
  assert.equal(clientLogState({ path: "a", exists: false, source: "saved" }).ok, false);
  assert.match(clientLogState({ path: "a", exists: true, size: 0, source: "saved" }).text, /abra o jogo/);
  assert.match(clientLogState({ path: "a", exists: true, size: 5, source: "env" }).text, /TRUEDIV_CLIENT_LOG/);
});


test("finds the default Epic Games Path of Exile 2 log without registry entries", async () => {
  const clientLog = "C:\\Program Files\\Epic Games\\PathOfExile2\\logs\\Client.txt";
  const fs = fakeFs({ [clientLog]: { mtimeMs: 5 } });
  const result = await detectClientLog({ fs, readRegistry: registry({}), drives: ["C:\\"] });
  assert.equal(result.path, clientLog);
});
