import assert from "node:assert/strict";
import { test } from "node:test";
import { component, mount, settle, text, vue } from "./click_dom.mjs";

for (const [reason, detail] of [
  ["database", "O banco de dados está corrompido e não abre. Feche o TrueDiv e execute truediv-engine.exe restore."],
  ["busy", "O banco de dados está em uso por outro processo."],
]) {
  test(`Backups desabilita a cópia com o motivo da parada do motor (${reason})`, async (t) => {
    const BackupsSettingsSection = await component("dashboard/settings/BackupsSettingsSection.vue");
    const engine = vue.reactive({ unavailable: detail });
    const commands = [];
    const view = mount(() => vue.h(BackupsSettingsSection, {
      unavailable: engine.unavailable,
      onBackup: (...args) => commands.push(args),
    }));
    t.after(view.unmount);
    const [copy] = view.button("Fazer cópia agora");
    assert.equal(copy.disabled, true);
    assert.ok(text(view.find(({ props }) => props.role === "status")).includes(detail));
    await view.click(copy);
    assert.deepEqual(commands, []);
    engine.unavailable = null;
    await settle();
    await view.click(view.button("Fazer cópia agora")[0]);
    assert.deepEqual(commands, [["backup_now", undefined]]);
  });
}

test("confere as cópias antes de oferecer a restauração e explica a cópia danificada", async (t) => {
  const BackupsSection = await component("dashboard/BackupsSection.vue");
  const state = vue.reactive({ backups: null, busy: false });
  const commands = [];
  const view = mount(() =>
    vue.h(BackupsSection, {
      ...state,
      onBackup: (...args) => commands.push(args),
    }),
  );
  t.after(view.unmount);

  assert.equal(
    text(view.find(({ props }) => props.role === "status")),
    "Conferindo as cópias…",
  );
  assert.equal(view.button("Restaurar").length, 0);
  const reason = "Cópia danificada: não dá para restaurar";
  const common = {
    at: "2026-12-02T09:00:00Z",
    kind: "manual",
    size: 4096,
    schema: 1,
  };
  state.backups = {
    items: [
      { ...common, name: "danificada.db", restorable: false, reason },
      { ...common, name: "boa.db", restorable: true, reason: null },
    ],
  };
  await settle();
  const [damaged, good] = view.button("Restaurar…");
  assert.equal(damaged.disabled, true);
  assert.match(text(damaged.parent.parent), new RegExp(reason));
  await view.click(damaged);
  assert.equal(view.button("Restaurar esta cópia").length, 0);

  await view.click(good);
  const [confirm] = view.button("Restaurar esta cópia");
  state.busy = "backup_now";
  await settle();
  await view.click(confirm);
  assert.deepEqual(commands, []);
  state.busy = false;
  await settle();
  await view.click(confirm);
  assert.deepEqual(commands, [
    ["backup_restore", { name: "boa.db", confirm: true }],
  ]);
});
