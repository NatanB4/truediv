// Tests for the engine state (L16) and the startup check (W6): overlay/src/engineHealth.js.
// Run: node --test tools/engine_health_test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  STALE_MS,
  engineProblem,
  startupChecks,
} from "../overlay/src/engineHealth.js";

const NOW = Date.parse("2026-11-26T12:00:00Z");
const okHealth = {
  log: { ok: true, status: "reading", path: "C:/PoE2/logs/Client.txt" },
  game: { pid: 7, running: true },
  inventory_key: { key: "I", confirmed: true },
  offline: false,
};

test("motor parado pelo processo principal vence tudo", () => {
  assert.equal(
    engineProblem(
      {
        alive: true,
        health: okHealth,
        engineStatus: "stopped",
        lastStateAt: NOW,
      },
      NOW,
    ).kind,
    "stopped",
  );
});

test("sem state por mais de 5 s: números velhos", () => {
  const live = {
    alive: true,
    health: okHealth,
    engineStatus: "running",
    lastStateAt: NOW - STALE_MS - 1,
  };
  assert.equal(engineProblem(live, NOW).kind, "stale");
  assert.equal(engineProblem({ ...live, lastStateAt: NOW - 1000 }, NOW), null);
});

test("log inacessível no meio da sessão", () => {
  const health = {
    ...okHealth,
    log: { ok: false, status: "missing", path: "x" },
  };
  const problem = engineProblem(
    { alive: true, health, engineStatus: "running", lastStateAt: NOW },
    NOW,
  );
  assert.equal(problem.kind, "log");
  assert.match(problem.title, /não encontrado/);
});

test('antes do primeiro state não há problema (a tela já diz "Preparando o motor…")', () => {
  assert.equal(
    engineProblem(
      { alive: false, health: null, engineStatus: null, lastStateAt: 0 },
      NOW,
    ),
    null,
  );
});

const display = {
  scale: 1.25,
  displays: 2,
  overlay_visible: true,
  overlay_on_screen: true,
};

test("tudo certo: todas as linhas ok e sem ação", () => {
  const live = {
    health: okHealth,
    prices: { league: "Runes of Aldur", ninja_at: "2026-11-26T11:00:00Z" },
  };
  const rows = startupChecks(live, display, NOW);
  assert.deepEqual(
    rows.map((r) => r.id),
    ["log", "game", "key", "league", "price", "screen"],
  );
  assert.ok(rows.every((r) => r.ok === true && r.action === null));
  assert.match(rows.at(-1).detail, /125% · 2 telas/);
});

test("cada problema traz a ação que resolve", () => {
  const health = {
    log: { ok: false, status: "denied", path: "x" },
    game: { pid: null, running: false },
    inventory_key: { key: null, confirmed: false },
    offline: false,
  };
  const live = {
    health,
    prices: { league: "Runes of Aldur", ninja_at: "2026-11-20T00:00:00Z" },
  };
  const rows = Object.fromEntries(
    startupChecks(live, { ...display, overlay_on_screen: false }, NOW).map(
      (r) => [r.id, r],
    ),
  );
  assert.equal(rows.log.action.kind, "choose-log");
  assert.equal(rows.game.ok, null); // waiting for the game is not a problem
  assert.equal(rows.key.action.kind, "settings-key");
  assert.equal(rows.price.action.kind, "refresh-prices");
  assert.equal(rows.screen.action.kind, "place-overlay");
});

test("datas por categoria (W7) e modo sem rede não oferecem baixar", () => {
  const prices = {
    league: "Runes of Aldur",
    categories: [
      {
        category: "currency",
        label: "Moedas",
        fetched_at: "2026-11-26T11:30:00Z",
      },
      {
        category: "uniques",
        label: "Únicos",
        fetched_at: "2026-11-24T00:00:00Z",
      },
    ],
  };
  const rows = startupChecks(
    { health: { ...okHealth, offline: true }, prices },
    null,
    NOW,
  );
  const byId = Object.fromEntries(rows.map((r) => [r.id, r]));
  assert.equal(byId["price:currency"].ok, true);
  assert.equal(byId["price:uniques"].ok, false);
  assert.equal(byId["price:uniques"].action.kind, null);
  assert.ok(!("screen" in byId));
});

test("primeira abertura offline sem cotações informa que o cache está vazio", () => {
  const rows = startupChecks({ health: { ...okHealth, offline: true }, prices: { ninja_at: null } }, null, NOW);
  assert.match(rows.find(({ id }) => id === "price").action.label, /sem cotações salvas/i);
});

test("tecla do inventário: letra, dígito ou F1–F12; nunca Esc ou Enter", async () => {
  const { inventoryKeyName } = await import("../overlay/src/engineHealth.js");
  assert.equal(inventoryKeyName("i"), "I");
  assert.equal(inventoryKeyName("F12"), "F12");
  assert.equal(inventoryKeyName("7"), "7");
  for (const bad of [
    "Escape",
    "Enter",
    " ",
    "Tab",
    "F13",
    "F0",
    "Shift",
    "ç",
    "",
    null,
  ])
    assert.equal(inventoryKeyName(bad), null);
});

test("liga da W7: não confirmada vira atenção, sem segundo pedido de confirmação", () => {
  const live = {
    health: okHealth,
    league: {
      id: "Runes of Aldur",
      name: "Runes of Aldur",
      confirmed: false,
      chosen_by: null,
    },
    prices: {
      league: "Runes of Aldur",
      ninja_at: "2026-11-26T11:00:00Z",
      categories: [],
    },
  };
  const league = startupChecks(live, null, NOW).find((r) => r.id === "league");
  assert.equal(league.ok, false);
  assert.match(league.label, /não confirmada/);
  assert.equal(league.action, null);
  live.league.confirmed = true;
  assert.equal(
    startupChecks(live, null, NOW).find((r) => r.id === "league").ok,
    true,
  );
});

test("motor parado com mensagem do processo principal (não sobe ou desistiu): a faixa mostra a mensagem", () => {
  const detail = "Não foi possível iniciar o motor. Reinstale o TrueDiv ou confira se o antivírus bloqueou o arquivo.";
  const problem = engineProblem({ alive: false, health: null, engineStatus: "stopped", engineDetail: detail, lastStateAt: 0 }, NOW);
  assert.equal(problem.kind, "stopped");
  assert.equal(problem.detail, detail);
  assert.equal(engineProblem({ alive: false, engineStatus: "stopped", lastStateAt: 0 }, NOW).detail, "Reiniciando o motor…");
});

test("tecla automática: o aviso vem em toda linha que pede ou mostra a tecla, e não afirma punição", async () => {
  const { keyRiskText, keyRiskAcknowledgement } = await import("../overlay/src/keyRisk.js");
  assert.equal(
    keyRiskText(),
    "Atenção: as regras da GGG não permitem tecla enviada automaticamente. Usar pode levar ao encerramento da sua conta. Vem desligada: ligue só se aceitar esse risco.",
  );
  assert.doesNotMatch(keyRiskText(), /será|vai ser|banid/i);
  assert.match(keyRiskAcknowledgement(), /Li o aviso/);
  for (const inventory_key of [null, { key: "I", confirmed: false }, { key: "I", confirmed: true }]) {
    const rows = startupChecks({ health: { ...okHealth, inventory_key } }, display, NOW);
    assert.equal(rows.find((r) => r.id === "key").warning, keyRiskText());
    assert.ok(rows.every((r) => r.id === "key" || !r.warning), "só a tecla leva o aviso");
  }
});
