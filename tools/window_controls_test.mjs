import assert from "node:assert/strict";
import { test } from "node:test";
import {
  component,
  focus,
  freeClock,
  holdClock,
  mount,
  settle,
  text,
  time,
  vue,
} from "./click_dom.mjs";
import { bootMain } from "./electron_main_kit.mjs";
import { renderer } from "./render_kit.mjs";
import "./overlay_placement_checks.mjs";

test("a primeira abertura sem Client.txt e as seguintes mostram as duas janelas", async () => {
  const first = await bootMain({ clientLog: null });
  for (const main of [first, await bootMain({ folder: first.folder })]) {
    main.overlay.emit("ready-to-show");
    const [, dashboard] = main.windows;
    assert.equal(main.overlay.visible, true);
    assert.ok(dashboard, "dashboard criada ao abrir");
    assert.equal(dashboard.visible, true);
  }
});

test("a abertura, os ajustes, a restauração e a segunda instância só avisam sobre a visibilidade", async () => {
  const main = await bootMain();
  const overlay = main.overlay.load();
  const dashboard = main.openDashboard().load();
  const end = [overlay.sent.length, dashboard.sent.length];
  overlay.emit("ready-to-show");
  dashboard.ask("overlay-visible", false);
  dashboard.ask("show-overlay");
  overlay.minimize();
  overlay.restore();
  overlay.ask("overlay-visible", false);
  main.app.emit("second-instance");
  for (const [index, target] of [overlay, dashboard].entries()) {
    assert.deepEqual(
      target.sent.slice(end[index]),
      [true, false, true, false, true, false, true].map((visible) => [
        "overlay-visibility",
        visible,
      ]),
    );
  }
});

test("o olho tem o nome Ocultar overlay e é a única saída da barra do overlay", async () => {
  const draw = await renderer({
    OverlayHeader: "components/OverlayHeader.vue",
  });
  const { html } = await draw("OverlayHeader", { hovered: true });
  assert.match(
    html,
    /<button[^>]*title="Ocultar overlay"[^>]*aria-label="Ocultar overlay"/,
  );
  assert.doesNotMatch(html, /aria-label="Fechar"/);
});

test("o botão da dashboard mantém o nome e a dica quando vira apenas um ícone", async () => {
  const draw = await renderer({ OverlayToggle: "dashboard/OverlayToggle.vue" });
  for (const [visible, label] of [[false, "Mostrar overlay"], [true, "Ocultar overlay"]]) {
    const { text, html } = await draw("OverlayToggle", { visible });
    assert.equal(text, label);
    assert.ok(html.includes(`title="${label}"`));
  }
});

test("o botão da dashboard mostra o overlay oculto ao clicar", async (t) => {
  const main = await bootMain();
  const dashboard = main.openDashboard().load();
  main.overlay.emit("ready-to-show");
  main.overlay.ask("overlay-visible", false);
  const Toggle = await component("dashboard/OverlayToggle.vue");
  const view = mount(() =>
    vue.h(Toggle, {
      onToggle: (visible) => dashboard.ask("overlay-visible", visible),
    }),
  );
  t.after(() => view.unmount());
  await view.click(view.button("Mostrar overlay")[0]);
  assert.equal(dashboard.ask("get-overlay-visible"), true);
});

test("ocultar pelo olho e mostrar pela dashboard é imediato e o motor continua", async (t) => {
  const main = await bootMain();
  t.after(() => main.app.emit("before-quit"));
  const overlay = main.overlay.load();
  const dashboard = main.openDashboard().load();
  overlay.emit("ready-to-show");
  main.engine.emit("spawn");
  await main.engine.say({ type: "state" });
  const end = [overlay.sent.length, dashboard.sent.length];
  overlay.ask("overlay-visible", false);
  assert.equal(dashboard.ask("get-overlay-visible"), false);
  assert.equal(main.app.quits, 0);
  assert.equal(dashboard.destroyed || overlay.destroyed, false);
  overlay.ask("overlay-visible", true);
  assert.equal(dashboard.ask("get-overlay-visible"), false);
  dashboard.ask("overlay-visible", true);
  assert.equal(dashboard.ask("get-overlay-visible"), true);
  for (const [index, target] of [overlay, dashboard].entries()) {
    assert.deepEqual(target.sent.slice(end[index]), [
      ["overlay-visibility", false],
      ["overlay-visibility", true],
    ]);
  }
  await main.engine.say({ type: "state" });
  assert.equal(overlay.received.at(-1).type, "state");
  assert.equal(dashboard.received.at(-1).type, "state");
});

test("o X pede a escolha e cancelar não fecha nem minimiza", async () => {
  const main = await bootMain();
  const dashboard = main.openDashboard().load();
  dashboard.ask("close");
  assert.equal(dashboard.sent.at(-1)?.[0], "dashboard-close-requested");
  assert.equal(dashboard.destroyed || dashboard.minimized, false);
  dashboard.ask("dashboard-close-choice", "cancel");
  dashboard.ask("dashboard-close-choice", "quit");
  assert.equal(main.app.quits, 0);
  assert.equal(dashboard.destroyed || dashboard.minimized, false);
});

test("o diálogo oferece duas opções, foca Minimizar e deixa cancelar com Esc ou no fundo", async (t) => {
  holdClock();
  t.after(freeClock);
  const Dialog = await component("dashboard/DashboardCloseDialog.vue");
  const opened = vue.ref(false);
  const choices = [];
  const view = mount(() => [
    vue.h("button", "X"),
    opened.value &&
      vue.h(Dialog, {
        onChoose: (choice) => (choices.push(choice), (opened.value = false)),
      }),
  ]);
  t.after(() => view.unmount());
  const origin = view.button("X")[0];
  origin.focus();
  for (const option of ["quit", "minimize", "esc", "backdrop"]) {
    opened.value = true;
    await settle();
    assert.equal(text(focus()).trim(), "Minimizar");
    const dialog = view.find((el) => el.tag === "dialog");
    assert.equal(dialog.props["aria-modal"], "true");
    if (option === "esc") dialog.props.onCancel({ preventDefault() {} });
    else if (option === "backdrop") {
      const event = { target: dialog, currentTarget: dialog };
      dialog.props.onMousedown(event);
      dialog.props.onMouseup(event);
      time.now += 500;
      dialog.props.onClick(event);
    } else
      await view.click(
        view.button(option === "quit" ? "Fechar" : "Minimizar")[0],
      );
    await settle();
    assert.equal(
      view.find((el) => el.tag === "dialog"),
      undefined,
    );
    assert.equal(focus(), origin);
  }
  assert.deepEqual(choices, ["quit", "minimize", "cancel", "cancel"]);
});

test("mostrar e restaurar com o Windows recuperam o clique do overlay, sem acumular o arredondamento", async () => {
  const main = await bootMain({ rounding: 2 });
  const overlay = main.overlay.load();
  const dashboard = main.openDashboard().load();
  overlay.emit("ready-to-show");
  const { width } = overlay.bounds;
  overlay.ask("overlay-visible", false);
  dashboard.ask("show-overlay");
  assert.deepEqual(
    overlay.placed.slice(-2).map((bounds) => bounds.width),
    [width + 1, width],
  );
  overlay.minimize();
  const before = overlay.placed.length;
  overlay.restore();
  assert.deepEqual(
    overlay.placed.slice(before).map((bounds) => bounds.width),
    [width + 1, width],
  );
});

test("reparo do clique do Windows é adiado, limitado e ignora o arrasto", async (t) => {
  const main = await bootMain();
  t.mock.timers.enable({ apis: ["Date", "setImmediate"], now: 1_000 });
  const overlay = main.overlay;
  overlay.emit("ready-to-show");
  const before = overlay.placed.length;
  const move = (value) => {
    const param = Buffer.alloc(8);
    param.writeUInt32LE(value);
    overlay.hooks[0x0200](param);
  };
  move(1);
  t.mock.timers.tick(0);
  assert.equal(overlay.placed.length, before);
  move(0);
  assert.equal(overlay.placed.length, before);
  t.mock.timers.tick(0);
  assert.equal(overlay.placed.length, before + 2);
  move(0);
  t.mock.timers.tick(499);
  assert.equal(overlay.placed.length, before + 2);
  t.mock.timers.tick(1);
  overlay.hooks[0x0021]();
  t.mock.timers.tick(0);
  assert.equal(overlay.placed.length, before + 4);
});

test("Minimizar deixa a dashboard na barra e mantém o overlay e o motor", async (t) => {
  const main = await bootMain();
  t.after(() => main.app.emit("before-quit"));
  const dashboard = main.openDashboard().load();
  main.overlay.emit("ready-to-show");
  main.engine.emit("spawn");
  dashboard.ask("close");
  dashboard.ask("dashboard-close-choice", "minimize");
  assert.equal(dashboard.minimized, true);
  assert.equal(dashboard.destroyed, false);
  assert.equal(main.overlay.visible, true);
  assert.equal(main.app.quits, 0);
  assert.ok(!main.engine.written.some(({ cmd }) => cmd === "quit"));
});

test("Fechar pede a gravação do motor e aguarda a saída, inclusive durante a abertura do banco", async () => {
  for (const type of ["state", "db_wait"]) {
    let lateRestart;
    const main = await bootMain({
      modules: {
        "./client-log-setup.cjs": {
          createClientLogSetup({ restartEngine }) {
            lateRestart = restartEngine;
            return { startup: async () => {}, forLaunch: () => "Client.txt", onState() {} };
          },
        },
      },
    });
    const dashboard = main.openDashboard().load();
    let killed = 0;
    main.engine.kill = () => (killed += 1);
    main.engine.emit("spawn");
    await main.engine.say({ type });
    const lifecycle = {
      preventDefault: () => (lifecycle.waiting = true),
      waiting: false,
    };
    const quit = main.app.quit.bind(main.app);
    main.app.quit = () => {
      quit();
      main.app.emit("before-quit");
      main.app.emit("will-quit", lifecycle);
    };
    dashboard.ask("close");
    dashboard.ask("dashboard-close-choice", "quit");
    assert.equal(main.app.quits, 1);
    assert.deepEqual(main.engine.written.at(-1), { cmd: "quit" });
    const waiting = lifecycle.waiting;
    lateRestart();
    main.engine.emit("error", new Error("EPERM"));
    const quitsBeforeExit = main.app.quits;
    main.engine.die(0);
    assert.equal(waiting, true, type);
    assert.equal(
      killed,
      0,
      "uma busca tardia não pode matar o motor enquanto ele grava",
    );
    assert.equal(
      quitsBeforeExit,
      1,
      "um erro do processo vivo ainda não é uma saída",
    );
    assert.equal(main.app.quits, 2);
  }
});
