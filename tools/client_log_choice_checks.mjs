// The player's choice, the search, and the engine that could not be replaced: overlay/electron/client-log-setup.cjs. Imported by
// client_log_test.mjs (does not run on its own).
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
import { setup, steamLog } from "./client_log_kit.mjs";

const { MESSAGES } = createRequire(import.meta.url)("../overlay/electron/client-log-setup.cjs");
const { DEFAULT_LOG } = createRequire(import.meta.url)("../overlay/electron/client-log.cjs");

test("troca com o kill negado: devolve a falha, diz para fechar e abrir, e não finge que lê o novo", async () => {
  const old = "C:\\Steam\\logs\\Client.txt";
  const chosen = "D:\\PoE2\\logs\\Client.txt";
  let denied = true;
  const { api, handlers, saved, calls } = setup({ settings: { clientLog: old }, files: { [old]: {}, [chosen]: {} }, pick: chosen, restarted: () => !denied });
  await api.startup();
  assert.equal(api.forLaunch(), old);
  const answer = await handlers["choose-client-log"]("dashboard");
  assert.deepEqual(answer, { ok: false, message: MESSAGES.notApplied(chosen) });
  assert.match(answer.message, /[Ff]eche e abra o TrueDiv/);
  assert.equal(saved.clientLog, chosen, "o caminho fica salvo: ao reabrir, vale o novo");
  assert.equal((await api.status()).stale, true, "o motor no ar ainda lê o antigo");
  assert.equal(calls.sent.at(-1)[1].stale, true, "a dashboard recebe o aviso");
  // Selecting the same file again: previously said "Lendo o Client.txt" without changing anything.
  assert.deepEqual(await handlers["choose-client-log"]("dashboard"), { ok: false, message: MESSAGES.notApplied(chosen) });
  assert.equal(calls.restart, 2, "tenta de novo");
  denied = false;
  assert.deepEqual(await handlers["choose-client-log"]("dashboard"), { ok: true, message: MESSAGES.chosen(chosen) });
  assert.equal((await api.status()).stale, false);
  assert.equal(calls.restart, 3);
  await handlers["choose-client-log"]("dashboard");
  assert.equal(calls.restart, 3, "já lê este arquivo: sem reinício");
});

test("kill negado e o motor cai sozinho depois: o motor novo lê o salvo e o aviso some", async () => {
  const old = "C:\\Steam\\logs\\Client.txt";
  const chosen = "D:\\PoE2\\logs\\Client.txt";
  const { api, handlers } = setup({ settings: { clientLog: old }, files: { [old]: {}, [chosen]: {} }, pick: chosen, restarted: () => false });
  await api.startup();
  api.forLaunch();
  await handlers["choose-client-log"]("dashboard");
  assert.equal((await api.status()).stale, true);
  assert.equal(api.forLaunch(), chosen);
  assert.equal((await api.status()).stale, false);
});

test("voltar ao arquivo que o motor já lê, depois do kill negado, não derruba o motor à toa", async () => {
  const old = "C:\\Steam\\logs\\Client.txt";
  const chosen = "D:\\PoE2\\logs\\Client.txt";
  const picks = [chosen, old];
  const { api, handlers, calls, saved } = setup({ settings: { clientLog: old }, files: { [old]: {}, [chosen]: {} }, pick: () => picks.shift(), restarted: () => false });
  await api.startup();
  await handlers["choose-client-log"]("dashboard");
  assert.deepEqual(await handlers["choose-client-log"]("dashboard"), { ok: true, message: MESSAGES.chosen(old) });
  assert.equal(saved.clientLog, old);
  assert.equal(calls.restart, 1);
});

test("Procurar de novo e o achado tardio com o kill negado também avisam", async () => {
  const found = steamLog("D:\\SteamLibrary");
  let answer = null;
  const h = setup({ files: { [found]: {} }, settings: { clientLog: "Z:\\x\\logs\\Client.txt" }, detect: async () => ({ path: answer }), restarted: () => false });
  await h.api.startup();
  answer = found;
  assert.deepEqual(await h.handlers["find-client-log"]("dashboard"), { ok: false, message: MESSAGES.notApplied(found) });

  let release;
  const late = setup({ files: { [found]: {} }, detect: () => new Promise((resolve) => (release = resolve)), restarted: () => false });
  await late.api.startup(10);
  release({ path: found, installs: [] });
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.deepEqual(
    late.calls.sent.filter(([channel]) => channel === "engine").map(([, message]) => message),
    [{ type: "error", message: MESSAGES.notApplied(found) }],
    "ninguém esperava a resposta: o aviso vai para as janelas",
  );
});

test("a busca nunca grava por cima da escolha do jogador: escolheu enquanto a busca da abertura corria", async () => {
  let release;
  const chosen = "D:\\PoE2\\logs\\Client.txt";
  const found = steamLog("C:\\Steam");
  const h = setup({ files: { [chosen]: {}, [found]: {} }, pick: chosen, detect: () => new Promise((resolve) => (release = resolve)) });
  await h.api.startup(10);
  await h.handlers["choose-client-log"]("dashboard");
  assert.equal(h.calls.restart, 1);
  release({ path: found, installs: [] });
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(h.saved.clientLog, chosen);
  assert.equal(h.calls.restart, 1, "nem reinicia o motor");
});

test("a busca nunca grava por cima da escolha do jogador: Procurar de novo com o arquivo dele existindo", async () => {
  const chosen = "D:\\PoE2\\logs\\Client.txt";
  const found = steamLog("C:\\Steam");
  const picked = setup({ files: { [chosen]: {}, [found]: {} }, pick: chosen, detect: async () => ({ path: found }), settings: { clientLog: "Z:\\x\\logs\\Client.txt" } });
  await picked.api.startup();
  assert.equal(picked.saved.clientLog, found, "o salvo sumiu: vale o achado");
  await picked.handlers["choose-client-log"]("dashboard");
  const answer = await picked.handlers["find-client-log"]("dashboard");
  assert.deepEqual(answer, { ok: true, message: MESSAGES.kept(chosen, found) });
  assert.equal(picked.saved.clientLog, chosen);
  // Saved by a version that did not store the source: counts as a choice.
  const old = setup({ files: { [chosen]: {}, [found]: {} }, detect: async () => ({ path: found }), settings: { clientLog: chosen } });
  await old.api.startup();
  await old.handlers["find-client-log"]("dashboard");
  assert.equal(old.saved.clientLog, chosen);
});

test("o que a própria busca achou pode ser trocado por outra busca; o escolhido que sumiu, também", async () => {
  const [first, second] = [steamLog("C:\\Steam"), steamLog("D:\\SteamLibrary")];
  let answer = first;
  const h = setup({ files: { [first]: {}, [second]: {} }, detect: async () => ({ path: answer }), settings: { clientLog: "Z:\\x\\logs\\Client.txt" } });
  await h.api.startup();
  assert.equal(h.saved.clientLog, first);
  answer = second; // the player installed the game on another drive
  assert.equal((await h.handlers["find-client-log"]("dashboard")).ok, true);
  assert.equal(h.saved.clientLog, second);
  const gone = setup({ files: { [second]: {} }, detect: async () => ({ path: second }), settings: { clientLog: first, clientLogFrom: "player" } });
  await gone.api.startup();
  assert.equal(gone.saved.clientLog, second);
});

test("o achado é gravado como achado (cede ao que está no disco), e o escolhido como escolha", async () => {
  const found = steamLog("D:\\SteamLibrary");
  const h = setup({ files: { [found]: {} }, detect: async () => ({ path: found }), pick: "D:\\PoE2\\logs\\Client.txt", settings: { clientLog: "Z:\\x\\logs\\Client.txt" } });
  await h.api.startup();
  await h.handlers["choose-client-log"]("dashboard");
  assert.deepEqual(
    h.calls.saves.map(({ clientLogFrom }) => clientLogFrom),
    ["search", "player"],
  );
  assert.deepEqual(h.calls.weak, [true, false]);
});

test("escolheu enquanto a busca corria, num disco que ainda não responde: a busca atrasada também não passa por cima", async () => {
  let release;
  const found = steamLog("C:\\Steam");
  const chosen = "Z:\\PoE2\\logs\\Client.txt"; // stat fails: treat the file as missing
  const h = setup({ files: { [found]: {} }, pick: chosen, detect: () => new Promise((resolve) => (release = resolve)) });
  await h.api.startup(10);
  await h.handlers["choose-client-log"]("dashboard");
  release({ path: found, installs: [] });
  await new Promise((resolve) => setTimeout(resolve, 10));
  assert.equal(h.saved.clientLog, chosen);
});

test("antes de o motor subir, nada está desatualizado nem reinicia", async () => {
  const chosen = "D:\\PoE2\\logs\\Client.txt";
  const h = setup({ files: { [chosen]: {} }, pick: chosen, settings: { clientLog: "C:\\a\\logs\\Client.txt" } });
  assert.equal((await h.api.status()).stale, false);
  await h.handlers["choose-client-log"]("dashboard");
  assert.equal(h.calls.restart, 0);
  assert.equal((await h.api.status()).stale, false);
});

// The saved file is on an unresponsive drive: `stat` stalls until `release()` makes it fail. The player picks a file during the
// check that the search performs after finding another file.
test("escolheu no meio da conferência do salvo: a busca, que já tinha achado outro, não passa por cima", async () => {
  const dead = "Z:\\PoE2\\logs\\Client.txt";
  const chosen = "D:\\PoE2\\logs\\Client.txt";
  const found = steamLog("C:\\Steam");
  const held = [];
  const tick = () => new Promise((resolve) => setTimeout(resolve, 5));
  const stat = (file) => (file === dead ? new Promise((_, reject) => held.push(() => reject(new Error("ENOENT")))) : Promise.resolve({ isFile: () => true, size: 1 }));
  const release = () => held.splice(0).forEach((fail) => fail());
  const h = setup({ pick: chosen, settings: { clientLog: dead }, detect: async () => ({ path: found, installs: [] }), stat });
  await h.api.startup(5); // the deadline passes and the engine starts
  h.api.forLaunch();
  release();
  await tick(); // the search found another file and checks the saved one again
  assert.ok(held.length > 0, "a conferência ficou presa");
  await h.handlers["choose-client-log"]("dashboard");
  release();
  await tick();
  release();
  await tick();
  assert.equal(h.saved.clientLog, chosen);
  assert.equal(h.saved.clientLogFrom, "player");
  assert.equal(h.calls.restart, 1, "só a escolha dele trocou o motor");
});

test("a busca achou o mesmo arquivo que o jogador escolheu: continua sendo escolha dele, e a resposta é a de achado", async () => {
  const chosen = steamLog("C:\\Steam");
  const h = setup({ files: { [chosen]: {} }, settings: { clientLog: chosen, clientLogFrom: "player" }, detect: async () => ({ path: chosen.toUpperCase(), installs: [] }) });
  const answer = await h.handlers["find-client-log"]("dashboard");
  assert.deepEqual(answer, { ok: true, message: MESSAGES.found(chosen.toUpperCase()) });
  assert.deepEqual([h.saved.clientLog, h.saved.clientLogFrom], [chosen, "player"]);
});

test("sem nada salvo, o arquivo do lugar padrão não é escolha: o que a busca achou vale", async () => {
  const found = steamLog("D:\\Steam");
  const h = setup({ files: { [found]: {}, [DEFAULT_LOG]: {} }, detect: async () => ({ path: found, installs: [] }) });
  await h.handlers["find-client-log"]("dashboard");
  assert.deepEqual([h.saved.clientLog, h.saved.clientLogFrom], [found, "search"]);
});
