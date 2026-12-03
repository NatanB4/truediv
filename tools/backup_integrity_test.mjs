import assert from "node:assert/strict";
import { test } from "node:test";
import { component, mount, settle, text, vue } from "./click_dom.mjs";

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
